import os
import sqlite3
import hashlib
import logging
from datetime import datetime, timedelta

import numpy as np

from matching import settings

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS embeddings (
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    model_name TEXT NOT NULL,
    model_revision TEXT NOT NULL,
    library_version TEXT NOT NULL,
    dimension INTEGER NOT NULL,
    text_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    vector BLOB NOT NULL,
    PRIMARY KEY (entity_type, entity_id, model_name, model_revision)
);
CREATE INDEX IF NOT EXISTS idx_embeddings_created_at ON embeddings (created_at);
CREATE TABLE IF NOT EXISTS embedding_runs (
    run_at TEXT NOT NULL,
    model_name TEXT NOT NULL,
    model_revision TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    computed INTEGER NOT NULL,
    reused INTEGER NOT NULL,
    removed INTEGER NOT NULL,
    total_in_db INTEGER NOT NULL
);
"""


class ModelInfo:
    def __init__(self, model_name=settings.MODEL_NAME, revision=settings.MODEL_REVISION):
        self.model_name = model_name
        self.revision = revision
        self.library_version = ""


class SentenceEncoder(ModelInfo):
    def __init__(self, model_name=settings.MODEL_NAME, revision=settings.MODEL_REVISION, batch_size=32):
        super().__init__(model_name, revision)
        import sentence_transformers
        self.model = sentence_transformers.SentenceTransformer(model_name, revision=revision)
        self.library_version = "sentence-transformers " + sentence_transformers.__version__
        self.batch_size = batch_size

    def encode(self, texts):
        vectors = self.model.encode(list(texts), batch_size=self.batch_size, normalize_embeddings=True,
                                    convert_to_numpy=True, show_progress_bar=len(texts) > 200)
        return np.asarray(vectors, dtype=np.float32)


def now_iso():
    return datetime.now().isoformat(timespec="seconds")


def text_hash(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def to_blob(vector):
    return np.asarray(vector, dtype=np.float32).tobytes()


def from_blob(blob):
    return np.frombuffer(blob, dtype=np.float32)


def normalize(vector):
    norm = np.linalg.norm(vector)
    if norm == 0:
        return vector
    return vector / norm


def mean_vector(vectors):
    return normalize(np.mean(vectors, axis=0)).astype(np.float32)


def split_into_chunks(text, words_per_chunk=settings.CHUNK_WORDS, max_chunks=settings.MAX_CHUNKS_PER_CALL):
    words = text.split()
    chunks = []
    for start in range(0, len(words), words_per_chunk):
        chunks.append(" ".join(words[start:start + words_per_chunk]))
        if len(chunks) == max_chunks:
            break
    return chunks or [""]


class EmbeddingStore:
    def __init__(self, path=settings.EMBEDDINGS_DB):
        folder = os.path.dirname(path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        self.path = path
        self.connection = sqlite3.connect(path)
        self.connection.executescript(SCHEMA)

    def close(self):
        self.connection.close()

    def count(self):
        return self.connection.execute("SELECT COUNT(*) FROM embeddings").fetchone()[0]

    def fetch(self, entity_type, entity_id, model):
        return self.connection.execute(
            "SELECT text_hash, created_at, vector FROM embeddings "
            "WHERE entity_type = ? AND entity_id = ? AND model_name = ? AND model_revision = ?",
            (entity_type, entity_id, model.model_name, model.revision)).fetchone()

    def save(self, entity_type, entity_id, hash_value, vector, model):
        self.connection.execute(
            "INSERT OR REPLACE INTO embeddings VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (entity_type, entity_id, model.model_name, model.revision, model.library_version,
             int(len(vector)), hash_value, now_iso(), to_blob(vector)))

    def is_reusable(self, row, hash_value, oldest_allowed):
        return row is not None and row[0] == hash_value and row[1] >= oldest_allowed

    def embed(self, entity_type, items, encoder, max_age_days=settings.MAX_EMBEDDING_AGE_DAYS, chunked=False):
        oldest_allowed = (datetime.now() - timedelta(days=max_age_days)).isoformat(timespec="seconds")
        vectors = {}
        to_compute = []
        for entity_id, text in items:
            hash_value = text_hash(text)
            row = self.fetch(entity_type, entity_id, encoder)
            if self.is_reusable(row, hash_value, oldest_allowed):
                vectors[entity_id] = from_blob(row[2])
            else:
                to_compute.append((entity_id, text, hash_value))

        if to_compute:
            log.info("%s: computing %d embeddings with %s", entity_type, len(to_compute), encoder.model_name)
            new_vectors = self.compute(to_compute, encoder, chunked)
            for (entity_id, _, hash_value), vector in zip(to_compute, new_vectors):
                self.save(entity_type, entity_id, hash_value, vector, encoder)
                vectors[entity_id] = vector
            self.connection.commit()

        self.log_run(entity_type, encoder, len(to_compute), len(items) - len(to_compute), 0)
        return vectors

    def compute(self, to_compute, encoder, chunked):
        if not chunked:
            return list(encoder.encode([text for _, text, _ in to_compute]))
        chunk_texts = []
        owners = []
        for position, (_, text, _) in enumerate(to_compute):
            for chunk in split_into_chunks(text):
                chunk_texts.append(chunk)
                owners.append(position)
        chunk_vectors = encoder.encode(chunk_texts)
        owners = np.array(owners)
        return [mean_vector(chunk_vectors[owners == position]) for position in range(len(to_compute))]

    def save_derived(self, entity_type, entries, model):
        changed = 0
        for entity_id, (hash_value, vector) in entries.items():
            row = self.fetch(entity_type, entity_id, model)
            if row is None or row[0] != hash_value:
                self.save(entity_type, entity_id, hash_value, vector, model)
                changed += 1
        self.connection.commit()
        self.log_run(entity_type, model, changed, len(entries) - changed, 0)

    def vectors(self, entity_type, model):
        rows = self.connection.execute(
            "SELECT entity_id, vector FROM embeddings "
            "WHERE entity_type = ? AND model_name = ? AND model_revision = ? ORDER BY entity_id",
            (entity_type, model.model_name, model.revision)).fetchall()
        if not rows:
            return [], np.zeros((0, 0), dtype=np.float32)
        return [row[0] for row in rows], np.vstack([from_blob(row[1]) for row in rows])

    def nearest(self, query_type, query_id, target_type, model, k=settings.TOP_K):
        row = self.fetch(query_type, query_id, model)
        if row is None:
            return []
        target_ids, matrix = self.vectors(target_type, model)
        if not target_ids:
            return []
        scores = matrix @ from_blob(row[2])
        order = np.argsort(-scores)[:k]
        return [(target_ids[position], float(scores[position])) for position in order]

    def remove_missing(self, entity_type, kept_ids, model):
        stored = self.connection.execute(
            "SELECT entity_id FROM embeddings WHERE entity_type = ? AND model_name = ? AND model_revision = ?",
            (entity_type, model.model_name, model.revision)).fetchall()
        missing = [(entity_type, row[0], model.model_name, model.revision)
                   for row in stored if row[0] not in kept_ids]
        self.connection.executemany(
            "DELETE FROM embeddings WHERE entity_type = ? AND entity_id = ? AND model_name = ? AND model_revision = ?",
            missing)
        self.connection.commit()
        return len(missing)

    def remove_older_than(self, max_age_days):
        oldest_allowed = (datetime.now() - timedelta(days=max_age_days)).isoformat(timespec="seconds")
        cursor = self.connection.execute("DELETE FROM embeddings WHERE created_at < ?", (oldest_allowed,))
        self.connection.commit()
        return cursor.rowcount

    def remove_other_models(self, model):
        cursor = self.connection.execute(
            "DELETE FROM embeddings WHERE model_name != ? OR model_revision != ?",
            (model.model_name, model.revision))
        self.connection.commit()
        return cursor.rowcount

    def log_run(self, entity_type, model, computed, reused, removed):
        self.connection.execute(
            "INSERT INTO embedding_runs VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (now_iso(), model.model_name, model.revision, entity_type, computed, reused, removed, self.count()))
        self.connection.commit()

    def statistics(self):
        return self.connection.execute(
            "SELECT entity_type, model_name, model_revision, COUNT(*), MIN(created_at), MAX(created_at) "
            "FROM embeddings GROUP BY entity_type, model_name, model_revision "
            "ORDER BY entity_type, model_name").fetchall()

    def recent_runs(self, limit=10):
        return self.connection.execute(
            "SELECT run_at, entity_type, computed, reused, removed, total_in_db FROM embedding_runs "
            "ORDER BY rowid DESC LIMIT ?", (limit,)).fetchall()

    def size_megabytes(self):
        return os.path.getsize(self.path) / 1_000_000
