import os
import csv
import logging

import numpy as np

from matching.researchers import publication_id

log = logging.getLogger(__name__)

PER_CALL_COLUMNS = ["call_id", "call_title", "funder", "deadline", "rank", "researcher_id", "researcher",
                    "score", "closest_publication", "url"]
PER_RESEARCHER_COLUMNS = ["researcher_id", "researcher", "department", "rank", "call_id", "call_title",
                          "funder", "deadline", "score", "closest_publication", "url"]
PER_CATEGORY_COLUMNS = ["category", "calls_in_category", "rank", "researcher_id", "researcher", "score",
                        "best_call_id", "best_call_title"]


class PublicationIndex:
    def __init__(self, researchers, publication_vectors):
        self.titles = {}
        self.matrices = {}
        for researcher in researchers:
            titles = []
            vectors = []
            for publication in researcher["publications"]:
                identifier = publication_id(researcher["id"], publication)
                if identifier in publication_vectors:
                    titles.append(publication["title"])
                    vectors.append(publication_vectors[identifier])
            if vectors:
                self.titles[researcher["id"]] = titles
                self.matrices[researcher["id"]] = np.vstack(vectors)

    def closest(self, researcher_id, call_vector):
        if researcher_id not in self.matrices:
            return "", 0.0
        scores = self.matrices[researcher_id] @ call_vector
        best = int(np.argmax(scores))
        return self.titles[researcher_id][best], float(scores[best])


def score_matrix(call_matrix, researcher_matrix):
    return call_matrix @ researcher_matrix.T


def ranked_positions(scores, top_k, threshold):
    positions = []
    for position in np.argsort(-scores)[:top_k]:
        if scores[position] < threshold:
            break
        positions.append(int(position))
    return positions


def top_per_call(calls, researchers, scores, call_matrix, index, top_k, threshold):
    rows = []
    for i, call in enumerate(calls):
        for rank, j in enumerate(ranked_positions(scores[i], top_k, threshold), start=1):
            researcher = researchers[j]
            title, _ = index.closest(researcher["id"], call_matrix[i])
            rows.append({
                "call_id": call["id"], "call_title": call["title"], "funder": call["funder"],
                "deadline": call["deadline"], "rank": rank, "researcher_id": researcher["id"],
                "researcher": researcher["name"], "score": round(float(scores[i, j]), 3),
                "closest_publication": title, "url": call["url"],
            })
    return rows


def top_per_researcher(calls, researchers, scores, call_matrix, index, top_k, threshold):
    rows = []
    for j, researcher in enumerate(researchers):
        for rank, i in enumerate(ranked_positions(scores[:, j], top_k, threshold), start=1):
            call = calls[i]
            title, _ = index.closest(researcher["id"], call_matrix[i])
            rows.append({
                "researcher_id": researcher["id"], "researcher": researcher["name"],
                "department": researcher.get("department", ""), "rank": rank, "call_id": call["id"],
                "call_title": call["title"], "funder": call["funder"], "deadline": call["deadline"],
                "score": round(float(scores[i, j]), 3), "closest_publication": title, "url": call["url"],
            })
    return rows


def top_per_category(calls, researchers, scores, top_k, threshold):
    rows = []
    for category in sorted(set(call["category"] for call in calls)):
        call_positions = [i for i, call in enumerate(calls) if call["category"] == category]
        category_scores = scores[call_positions]
        best_scores = category_scores.max(axis=0)
        best_calls = category_scores.argmax(axis=0)
        for rank, j in enumerate(ranked_positions(best_scores, top_k, threshold), start=1):
            best_call = calls[call_positions[best_calls[j]]]
            rows.append({
                "category": category, "calls_in_category": len(call_positions), "rank": rank,
                "researcher_id": researchers[j]["id"], "researcher": researchers[j]["name"],
                "score": round(float(best_scores[j]), 3), "best_call_id": best_call["id"],
                "best_call_title": best_call["title"],
            })
    return rows


def write_rows(rows, path, columns):
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
    log.info("%d rows saved in %s", len(rows), path)
