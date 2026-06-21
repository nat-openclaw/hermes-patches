#!/usr/bin/env python3
"""
Long-Term Memory (Dreaming) - SQLite-backed memory store for Hermes.
Persists beyond the ~2200 char injection limit.
"""

import sqlite3
import argparse
import json
import os
import sys
import re
import math
import hashlib
import struct
from pathlib import Path
from datetime import datetime

DB_PATH = Path(os.getenv("HERMES_LTM_DB_PATH", str(Path.home() / ".hermes" / "long-term-memory.db")))

def get_db():
    db = sqlite3.connect(str(DB_PATH))
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    return db

def init_db():
    db = get_db()
    db.executescript("""
        CREATE TABLE IF NOT EXISTS memories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category TEXT NOT NULL,
            key TEXT NOT NULL,
            content TEXT NOT NULL,
            tags TEXT,
            created_at TEXT DEFAULT (datetime('now')),
            last_accessed TEXT,
            access_count INTEGER DEFAULT 0
        );
        
        CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
            key, content, tags,
            content=memories,
            content_rowid=id
        );

        CREATE TABLE IF NOT EXISTS memory_embeddings (
            memory_id INTEGER PRIMARY KEY,
            model TEXT NOT NULL,
            dim INTEGER NOT NULL,
            embedding BLOB NOT NULL,
            updated_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY(memory_id) REFERENCES memories(id) ON DELETE CASCADE
        );
        
        -- Triggers to keep FTS in sync
        CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
            INSERT INTO memories_fts(rowid, key, content, tags) 
            VALUES (new.id, new.key, new.content, new.tags);
        END;
        
        CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
            INSERT INTO memories_fts(memories_fts, rowid, key, content, tags) 
            VALUES ('delete', old.id, old.key, old.content, old.tags);
            DELETE FROM memory_embeddings WHERE memory_id = old.id;
        END;
        
        CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE ON memories BEGIN
            INSERT INTO memories_fts(memories_fts, rowid, key, content, tags) 
            VALUES ('delete', old.id, old.key, old.content, old.tags);
            INSERT INTO memories_fts(rowid, key, content, tags) 
            VALUES (new.id, new.key, new.content, new.tags);
        END;
    """)
    db.commit()
    db.close()



def embedding_text(row):
    tags = row['tags'] if isinstance(row, sqlite3.Row) else row.get('tags')
    return f"{row['key']}\n{tags or ''}\n{row['content']}"

class LocalEmbedder:
    """Local embedding provider with a dependency-free fallback.

    Prefer sentence-transformers if available and already configured locally.
    Otherwise use a deterministic hashed word/char n-gram vector. The fallback is
    not as smart as a transformer, but it is local, fast, and still catches fuzzy
    vocabulary overlap better than pure FTS.
    """
    def __init__(self):
        self.model_name = os.getenv('HERMES_LTM_EMBED_MODEL', 'local-hash-v1')
        self.dim = int(os.getenv('HERMES_LTM_EMBED_DIM', '384'))
        self._model = None
        if self.model_name != 'local-hash-v1':
            try:
                from sentence_transformers import SentenceTransformer
                self._model = SentenceTransformer(self.model_name)
                self.dim = self._model.get_sentence_embedding_dimension()
            except Exception as e:
                print(json.dumps({"warning": f"Falling back to local-hash-v1 embeddings: {e}"}), file=sys.stderr)
                self.model_name = 'local-hash-v1'
                self.dim = 384

    def embed(self, text):
        if self._model is not None:
            vec = self._model.encode([text], normalize_embeddings=True)[0].tolist()
            return [float(x) for x in vec]
        return self._hash_embed(text)

    def _hash_embed(self, text):
        vec = [0.0] * self.dim
        tokens = re.findall(r"[a-z0-9]+", text.lower())
        pieces = tokens[:]
        compact = " ".join(tokens)
        pieces.extend(compact[i:i+3] for i in range(max(0, len(compact) - 2)))
        for piece in pieces:
            h = int(hashlib.blake2b(piece.encode('utf-8'), digest_size=8).hexdigest(), 16)
            idx = h % self.dim
            sign = 1.0 if (h >> 1) & 1 else -1.0
            weight = 1.0 if len(piece) > 3 else 0.5
            vec[idx] += sign * weight
        norm = math.sqrt(sum(x*x for x in vec)) or 1.0
        return [x / norm for x in vec]

def pack_embedding(vec):
    return struct.pack(f"{len(vec)}f", *vec)

def unpack_embedding(blob, dim):
    return struct.unpack(f"{dim}f", blob)

def cosine(a, b):
    return sum(x*y for x, y in zip(a, b))

def upsert_embedding(db, memory_id, text, embedder=None):
    embedder = embedder or LocalEmbedder()
    vec = embedder.embed(text)
    db.execute(
        """INSERT INTO memory_embeddings (memory_id, model, dim, embedding, updated_at)
           VALUES (?, ?, ?, ?, datetime('now'))
           ON CONFLICT(memory_id) DO UPDATE SET
             model=excluded.model, dim=excluded.dim, embedding=excluded.embedding, updated_at=datetime('now')""",
        (memory_id, embedder.model_name, len(vec), pack_embedding(vec))
    )

def ensure_embeddings(db):
    init_db()
    rows = db.execute("""
        SELECT m.* FROM memories m
        LEFT JOIN memory_embeddings e ON e.memory_id = m.id
        WHERE e.memory_id IS NULL
    """).fetchall()
    if not rows:
        return 0
    embedder = LocalEmbedder()
    for row in rows:
        upsert_embedding(db, row['id'], embedding_text(row), embedder)
    db.commit()
    return len(rows)

def vector_search_rows(db, query, limit):
    ensure_embeddings(db)
    embedder = LocalEmbedder()
    qvec = embedder.embed(query)
    rows = db.execute("""
        SELECT m.*, e.model, e.dim, e.embedding
        FROM memory_embeddings e
        JOIN memories m ON m.id = e.memory_id
    """).fetchall()
    scored = []
    for row in rows:
        if row['dim'] != len(qvec):
            upsert_embedding(db, row['id'], embedding_text(row), embedder)
            emb = qvec if False else None
            refreshed = db.execute("SELECT dim, embedding FROM memory_embeddings WHERE memory_id = ?", (row['id'],)).fetchone()
            vec = unpack_embedding(refreshed['embedding'], refreshed['dim'])
        else:
            vec = unpack_embedding(row['embedding'], row['dim'])
        scored.append((cosine(qvec, vec), row))
    scored.sort(key=lambda x: x[0], reverse=True)
    return scored[:limit]

def vector(args):
    db = get_db()
    rows = vector_search_rows(db, args.query, args.limit or 5)
    results = []
    for score, row in rows:
        if score < (args.min_score if args.min_score is not None else -1.0):
            continue
        db.execute(
            "UPDATE memories SET last_accessed = datetime('now'), access_count = access_count + 1 WHERE id = ?",
            (row['id'],)
        )
        results.append({
            "id": row['id'],
            "category": row['category'],
            "key": row['key'],
            "content": row['content'],
            "tags": row['tags'],
            "score": round(float(score), 4)
        })
    db.commit()
    print(json.dumps({"found": bool(results), "count": len(results), "query": args.query, "memories": results}, indent=2))
    db.close()

def reindex(args):
    db = get_db()
    if args.force:
        db.execute("DELETE FROM memory_embeddings")
        db.commit()
    count = ensure_embeddings(db)
    total = db.execute("SELECT COUNT(*) AS cnt FROM memory_embeddings").fetchone()['cnt']
    model = db.execute("SELECT model FROM memory_embeddings LIMIT 1").fetchone()
    print(json.dumps({"success": True, "indexed": count, "total_embeddings": total, "model": model['model'] if model else None}))
    db.close()

def store(args):
    db = get_db()
    cur = db.execute(
        "INSERT INTO memories (category, key, content, tags) VALUES (?, ?, ?, ?)",
        (args.category, args.key, args.content, args.tags)
    )
    memory_id = cur.lastrowid
    upsert_embedding(db, memory_id, f"{args.key}\n{args.tags or ''}\n{args.content}")
    db.commit()
    print(json.dumps({"success": True, "message": f"Stored memory: {args.key}"}))
    db.close()

def search(args):
    db = get_db()
    query = args.query
    
    # Try FTS search first
    try:
        rows = db.execute("""
            SELECT m.*, rank
            FROM memories_fts fts
            JOIN memories m ON m.id = fts.rowid
            WHERE memories_fts MATCH ?
            ORDER BY rank
            LIMIT ?
        """, (query, args.limit or 10)).fetchall()
    except sqlite3.OperationalError:
        # Fallback to LIKE search
        pattern = f"%{query}%"
        rows = db.execute("""
            SELECT *, 0 as rank FROM memories
            WHERE key LIKE ? OR content LIKE ? OR tags LIKE ?
            LIMIT ?
        """, (pattern, pattern, pattern, args.limit or 10)).fetchall()
    
    results = []
    for row in rows:
        # Update access stats
        db.execute(
            "UPDATE memories SET last_accessed = datetime('now'), access_count = access_count + 1 WHERE id = ?",
            (row['id'],)
        )
        results.append({
            "id": row['id'],
            "category": row['category'],
            "key": row['key'],
            "content": row['content'],
            "tags": row['tags'],
            "created_at": row['created_at'],
            "access_count": row['access_count']
        })
    
    db.commit()
    print(json.dumps(results, indent=2))
    db.close()

def recall(args):
    """Search and return top N most relevant memories."""
    db = get_db()
    query = args.query
    
    try:
        rows = db.execute("""
            SELECT m.*, rank
            FROM memories_fts fts
            JOIN memories m ON m.id = fts.rowid
            WHERE memories_fts MATCH ?
            ORDER BY rank
            LIMIT ?
        """, (query, args.limit or 5)).fetchall()
    except sqlite3.OperationalError:
        pattern = f"%{query}%"
        rows = db.execute("""
            SELECT *, 0 as rank FROM memories
            WHERE key LIKE ? OR content LIKE ? OR tags LIKE ?
            ORDER BY access_count DESC
            LIMIT ?
        """, (pattern, pattern, pattern, args.limit or 5)).fetchall()
    
    results = []
    for row in rows:
        db.execute(
            "UPDATE memories SET last_accessed = datetime('now'), access_count = access_count + 1 WHERE id = ?",
            (row['id'],)
        )
        results.append({
            "id": row['id'],
            "category": row['category'],
            "key": row['key'],
            "content": row['content'],
            "tags": row['tags']
        })
    
    db.commit()
    
    if not results:
        print(json.dumps({"found": False, "message": f"No memories found for: {query}"}))
    else:
        print(json.dumps({"found": True, "count": len(results), "memories": results}, indent=2))
    db.close()

def context(args):
    """Smart multi-strategy search: tries multiple query variations and merges results."""
    db = get_db()
    raw_query = args.query
    limit = args.limit or 5
    
    # Generate query variations
    words = re.findall(r'\w+', raw_query.lower())
    variations = [
        raw_query,                    # original
        " OR ".join(words),           # any word matches
    ]
    
    # Also try individual important words (skip short/common ones)
    stopwords = {'the', 'a', 'an', 'is', 'are', 'was', 'were', 'what', 'how', 'when', 'where', 'why', 'do', 'does', 'did', 'my', 'your', 'our', 'their', 'this', 'that', 'it', 'in', 'on', 'at', 'to', 'for', 'of', 'with', 'and', 'or', 'not', 'from', 'by', 'getting', 'about', 'tell', 'know', 'some', 'any', 'which', 'there', 'then', 'than'}
    important_words = [w for w in words if len(w) > 2 and w not in stopwords]
    for w in important_words:
        variations.append(w)
    
    seen_ids = set()
    all_results = []
    
    # FTS5 search with all variations
    for var in variations:
        try:
            rows = db.execute("""
                SELECT m.*, rank
                FROM memories_fts fts
                JOIN memories m ON m.id = fts.rowid
                WHERE memories_fts MATCH ?
                ORDER BY rank
                LIMIT ?
            """, (var, limit)).fetchall()
            
            for row in rows:
                if row['id'] not in seen_ids:
                    seen_ids.add(row['id'])
                    all_results.append({
                        "id": row['id'],
                        "category": row['category'],
                        "key": row['key'],
                        "content": row['content'],
                        "tags": row['tags'],
                        "relevance": abs(row['rank']) if row['rank'] else 0
                    })
        except sqlite3.OperationalError:
            continue
    
    # LIKE fallback for words that FTS5 missed
    for word in important_words:
        pattern = f"%{word}%"
        try:
            rows = db.execute("""
                SELECT *, 0 as rank FROM memories
                WHERE key LIKE ? OR content LIKE ? OR tags LIKE ?
            """, (pattern, pattern, pattern)).fetchall()
            
            for row in rows:
                if row['id'] not in seen_ids:
                    seen_ids.add(row['id'])
                    all_results.append({
                        "id": row['id'],
                        "category": row['category'],
                        "key": row['key'],
                        "content": row['content'],
                        "tags": row['tags'],
                        "relevance": 0.1  # lower relevance than FTS5 hits
                    })
        except sqlite3.OperationalError:
            continue
    
    # Sort by relevance (higher = more relevant)
    all_results.sort(key=lambda x: -x['relevance'])
    top_results = all_results[:limit]
    
    if len(top_results) < limit:
        for score, row in vector_search_rows(db, raw_query, limit):
            if row['id'] not in seen_ids and score > 0.08:
                seen_ids.add(row['id'])
                top_results.append({
                    "id": row['id'],
                    "category": row['category'],
                    "key": row['key'],
                    "content": row['content'],
                    "tags": row['tags'],
                    "semantic_score": round(float(score), 4)
                })
                if len(top_results) >= limit:
                    break
    
    # Update access stats for returned results
    for r in top_results:
        db.execute(
            "UPDATE memories SET last_accessed = datetime('now'), access_count = access_count + 1 WHERE id = ?",
            (r['id'],)
        )
        r.pop('relevance', None)
    
    db.commit()
    
    if not top_results:
        print(json.dumps({"found": False, "message": f"No memories found for: {raw_query}"}))
    else:
        print(json.dumps({"found": True, "count": len(top_results), "query": raw_query, "memories": top_results}, indent=2))
    db.close()

def recent(args):
    """Show recently accessed or created memories."""
    db = get_db()
    limit = args.limit or 10
    
    # Recently accessed
    accessed = db.execute("""
        SELECT * FROM memories 
        WHERE last_accessed IS NOT NULL 
        ORDER BY last_accessed DESC 
        LIMIT ?
    """, (limit,)).fetchall()
    
    # Recently created
    created = db.execute("""
        SELECT * FROM memories 
        ORDER BY created_at DESC 
        LIMIT ?
    """, (limit,)).fetchall()
    
    print(json.dumps({
        "recently_accessed": [dict(r) for r in accessed],
        "recently_created": [dict(r) for r in created]
    }, indent=2))
    db.close()

def dupes(args):
    """Find duplicate memories (same key)."""
    db = get_db()
    
    dupes = db.execute("""
        SELECT key, COUNT(*) as cnt, GROUP_CONCAT(id) as ids, 
               GROUP_CONCAT(content, ' ||| ') as contents
        FROM memories
        GROUP BY key
        HAVING cnt > 1
        ORDER BY cnt DESC
    """).fetchall()
    
    results = []
    for d in dupes:
        contents = d['contents'].split(' ||| ')
        results.append({
            "key": d['key'],
            "count": d['cnt'],
            "ids": [int(x) for x in d['ids'].split(',')],
            "contents": contents
        })
    
    total = db.execute("SELECT COUNT(*) as cnt FROM memories").fetchone()['cnt']
    
    print(json.dumps({
        "total_memories": total,
        "duplicate_keys": len(results),
        "duplicates": results
    }, indent=2))
    db.close()

def dedupe(args):
    """Remove duplicate memories, keeping the most recent version of each key."""
    db = get_db()
    
    dupes = db.execute("""
        SELECT key, COUNT(*) as cnt, GROUP_CONCAT(id) as ids
        FROM memories
        GROUP BY key
        HAVING cnt > 1
    """).fetchall()
    
    removed = 0
    for d in dupes:
        ids = [int(x) for x in d['ids'].split(',')]
        # Keep the one with the highest access_count (most useful), then most recent
        rows = db.execute(
            f"SELECT id, access_count, created_at FROM memories WHERE id IN ({','.join('?' * len(ids))})",
            ids
        ).fetchall()
        
        # Sort: highest access_count first, then most recent
        rows.sort(key=lambda r: (-r['access_count'], r['created_at']), reverse=False)
        keep_id = rows[0]['id']
        
        for r in rows[1:]:
            db.execute("DELETE FROM memories WHERE id = ?", (r['id'],))
            removed += 1
    
    db.commit()
    db.close()
    
    print(json.dumps({"success": True, "removed": removed, "message": f"Removed {removed} duplicates, kept best version of each"}))

def consolidate(args):
    """Merge memories with the same key: keep the longest (most complete) version."""
    db = get_db()
    
    dupes = db.execute("""
        SELECT key, COUNT(*) as cnt, GROUP_CONCAT(id) as ids
        FROM memories
        GROUP BY key
        HAVING cnt > 1
    """).fetchall()
    
    merged = 0
    for d in dupes:
        ids = [int(x) for x in d['ids'].split(',')]
        rows = db.execute(
            f"SELECT * FROM memories WHERE id IN ({','.join('?' * len(ids))})",
            ids
        ).fetchall()
        
        # Sort: longest content first (most complete), then highest access_count
        rows.sort(key=lambda r: (-len(r['content']), -r['access_count']))
        keep = rows[0]
        
        # Merge tags from all versions
        all_tags = set()
        for r in rows:
            if r['tags']:
                all_tags.update(t.strip() for t in r['tags'].split(','))
        merged_tags = ','.join(sorted(all_tags - {''}))
        
        # Update the best version with merged tags
        db.execute(
            "UPDATE memories SET tags = ? WHERE id = ?",
            (merged_tags, keep['id'])
        )
        
        # Remove the rest
        for r in rows[1:]:
            db.execute("DELETE FROM memories WHERE id = ?", (r['id'],))
        
        merged += 1
    
    db.commit()
    db.close()
    
    print(json.dumps({"success": True, "merged": merged, "message": f"Consolidated {merged} duplicate groups, kept most complete version of each"}))

def list_memories(args):
    db = get_db()
    if args.category:
        rows = db.execute(
            "SELECT * FROM memories WHERE category = ? ORDER BY created_at DESC",
            (args.category,)
        ).fetchall()
    else:
        rows = db.execute("SELECT * FROM memories ORDER BY created_at DESC").fetchall()
    
    results = [dict(row) for row in rows]
    print(json.dumps(results, indent=2))
    db.close()

def forget(args):
    db = get_db()
    row = db.execute("SELECT * FROM memories WHERE id = ?", (args.id,)).fetchone()
    if row:
        db.execute("DELETE FROM memories WHERE id = ?", (args.id,))
        db.commit()
        print(json.dumps({"success": True, "message": f"Deleted: {row['key']}"}))
    else:
        print(json.dumps({"success": False, "message": f"No memory with id {args.id}"}))
    db.close()

def dream(args):
    """Consolidate: remove exact duplicates, compact tags, report stats."""
    db = get_db()
    
    # Find duplicate content
    dupes = db.execute("""
        SELECT content, COUNT(*) as cnt, GROUP_CONCAT(id) as ids
        FROM memories
        GROUP BY content
        HAVING cnt > 1
    """).fetchall()
    
    removed = 0
    for dupe in dupes:
        ids = [int(x) for x in dupe['ids'].split(',')]
        # Keep the oldest, remove the rest
        for keep_id in ids[1:]:
            db.execute("DELETE FROM memories WHERE id = ?", (keep_id,))
            removed += 1
    
    # Stats
    total = db.execute("SELECT COUNT(*) as cnt FROM memories").fetchone()['cnt']
    categories = db.execute(
        "SELECT category, COUNT(*) as cnt FROM memories GROUP BY category ORDER BY cnt DESC"
    ).fetchall()
    
    db.commit()
    db.close()
    
    print(json.dumps({
        "total_memories": total,
        "duplicates_removed": removed,
        "categories": {row['category']: row['cnt'] for row in categories}
    }, indent=2))

def main():
    parser = argparse.ArgumentParser(description="Long-Term Memory for Hermes")
    sub = parser.add_subparsers(dest="command", required=True)
    
    # store
    p_store = sub.add_parser("store", help="Store a new memory")
    p_store.add_argument("--category", "-c", required=True, help="Category: project, person, tool, decision, fact, preference, purchase")
    p_store.add_argument("--key", "-k", required=True, help="Short searchable title")
    p_store.add_argument("--content", "-n", required=True, help="Memory content")
    p_store.add_argument("--tags", "-t", help="Comma-separated tags")
    
    # search
    p_search = sub.add_parser("search", help="Full-text search memories")
    p_search.add_argument("query", help="Search query")
    p_search.add_argument("--limit", "-l", type=int, default=10, help="Max results")
    
    # recall
    p_recall = sub.add_parser("recall", help="Recall top N memories for a query")
    p_recall.add_argument("query", help="Search query")
    p_recall.add_argument("--limit", "-l", type=int, default=5, help="Max results")
    
    # context (NEW - smart multi-strategy search)
    p_context = sub.add_parser("context", help="Smart search: tries multiple strategies and merges results")
    p_context.add_argument("query", help="Natural language question or topic")
    p_context.add_argument("--limit", "-l", type=int, default=5, help="Max results")
    
    # vector search
    p_vector = sub.add_parser("vector", help="Semantic local vector search memories")
    p_vector.add_argument("query", help="Natural language question or topic")
    p_vector.add_argument("--limit", "-l", type=int, default=5, help="Max results")
    p_vector.add_argument("--min-score", type=float, default=None, help="Minimum cosine score")

    p_reindex = sub.add_parser("reindex", help="Build or rebuild local memory embeddings")
    p_reindex.add_argument("--force", action="store_true", help="Delete existing embeddings and rebuild")
    
    # recent (NEW - show recently accessed/created)
    p_recent = sub.add_parser("recent", help="Show recently accessed or created memories")
    p_recent.add_argument("--limit", "-l", type=int, default=10, help="Max results per list")
    
    # list
    p_list = sub.add_parser("list", help="List memories by category")
    p_list.add_argument("--category", "-c", help="Filter by category")
    
    # forget
    p_forget = sub.add_parser("forget", help="Delete a memory by ID")
    p_forget.add_argument("id", type=int, help="Memory ID")
    
    # dream
    sub.add_parser("dream", help="Consolidate and clean up memories")
    
    # dupes (NEW - find duplicate keys)
    sub.add_parser("dupes", help="Find memories with duplicate keys")
    
    # dedupe (NEW - remove duplicates, keep best version)
    sub.add_parser("dedupe", help="Remove duplicate memories, keeping best version")
    
    # consolidate (NEW - merge duplicates into one)
    sub.add_parser("consolidate", help="Merge memories with same key into one combined entry")
    
    # init (hidden)
    sub.add_parser("init", help="Initialize database")
    
    args = parser.parse_args()
    
    # Keep schema current for existing databases too.
    init_db()
    
    if args.command == "init":
        init_db()
        print(json.dumps({"success": True, "message": f"Database initialized at {DB_PATH}"}))
    elif args.command == "store":
        store(args)
    elif args.command == "search":
        search(args)
    elif args.command == "recall":
        recall(args)
    elif args.command == "context":
        context(args)
    elif args.command == "vector":
        vector(args)
    elif args.command == "reindex":
        reindex(args)
    elif args.command == "recent":
        recent(args)
    elif args.command == "list":
        list_memories(args)
    elif args.command == "forget":
        forget(args)
    elif args.command == "dream":
        dream(args)
    elif args.command == "dupes":
        dupes(args)
    elif args.command == "dedupe":
        dedupe(args)
    elif args.command == "consolidate":
        consolidate(args)

if __name__ == "__main__":
    main()
