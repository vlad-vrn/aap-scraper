import os
import argparse
import logging
from datetime import datetime

import numpy as np

import config
from matching import settings, ranking, projection
from matching.researchers import (collect_researchers, save_researchers, load_researchers, import_researchers,
                                  publication_id, publication_text)
from matching.calls import latest_calls_csv, load_calls, call_titles
from matching.embeddings import EmbeddingStore, SentenceEncoder, ModelInfo, mean_vector, text_hash

log = logging.getLogger("matching")

PER_CALL_FILE = "top_par_appel.csv"
PER_RESEARCHER_FILE = "top_par_chercheur.csv"
PER_CATEGORY_FILE = "top_par_categorie.csv"
PCA_FIGURE_FILE = "acp_chercheurs.png"
PCA_AXES_FILE = "acp_axes.txt"


def setup_logging(run_id):
    os.makedirs(config.LOG_DIR, exist_ok=True)
    log_file = os.path.join(config.LOG_DIR, "matching_" + run_id + ".log")
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        handlers=[logging.StreamHandler(), logging.FileHandler(log_file, encoding="utf-8")],
    )
    for noisy in ["sentence_transformers", "transformers", "httpx", "httpx2", "huggingface_hub", "trafilatura"]:
        logging.getLogger(noisy).setLevel(logging.WARNING)


def parse_arguments(argv=None):
    parser = argparse.ArgumentParser(description="Match the calls for proposals with the DVRC researchers.")
    parser.add_argument("--calls", help="CSV produced by main.py (default: the most recent one in data/output)")
    parser.add_argument("--refresh-researchers", action="store_true",
                        help="download the researcher profiles again (ESILV website + HAL)")
    parser.add_argument("--researchers-from",
                        help="import the researcher profiles from an existing JSON file instead of downloading them")
    parser.add_argument("--max-researchers", type=int, default=None,
                        help="with --refresh-researchers: only the first N researchers (test)")
    parser.add_argument("--top", type=int, default=settings.TOP_K, help="size of each ranking")
    parser.add_argument("--threshold", type=float, default=settings.THRESHOLD,
                        help="minimum cosine similarity to keep a match")
    parser.add_argument("--category", default=settings.CATEGORY_COLUMN, choices=["funder", "call_type", "source"],
                        help="column of the calls CSV used as category")
    parser.add_argument("--max-age-days", type=int, default=settings.MAX_EMBEDDING_AGE_DAYS,
                        help="embeddings older than this are computed again")
    parser.add_argument("--cleanup", action="store_true",
                        help="remove the embeddings of closed calls and the ones older than --max-age-days")
    parser.add_argument("--no-plot", action="store_true", help="skip the PCA figure")
    parser.add_argument("--stats", action="store_true", help="only print the statistics of the embeddings database")
    parser.add_argument("--researcher", help="only print the closest calls to this researcher id")
    parser.add_argument("--call", help="only print the closest researchers to this call id (source:source_id)")
    return parser.parse_args(argv)


def get_researchers(arguments):
    if arguments.researchers_from:
        researchers = import_researchers(arguments.researchers_from)
        save_researchers(researchers)
        return researchers
    if arguments.refresh_researchers or not os.path.exists(settings.RESEARCHERS_FILE):
        researchers = collect_researchers(arguments.max_researchers)
        save_researchers(researchers)
        return researchers
    return load_researchers()


def embed_researchers(researchers, store, encoder, max_age_days):
    items = []
    seen = set()
    for researcher in researchers:
        for publication in researcher["publications"]:
            identifier = publication_id(researcher["id"], publication)
            if identifier not in seen:
                seen.add(identifier)
                items.append((identifier, publication_text(publication)))
    publication_vectors = store.embed("publication", items, encoder, max_age_days)

    researcher_vectors = {}
    derived = {}
    for researcher in researchers:
        identifiers = sorted(set(publication_id(researcher["id"], publication)
                                 for publication in researcher["publications"]))
        identifiers = [identifier for identifier in identifiers if identifier in publication_vectors]
        if not identifiers:
            continue
        vector = mean_vector(np.vstack([publication_vectors[identifier] for identifier in identifiers]))
        researcher_vectors[researcher["id"]] = vector
        derived[researcher["id"]] = (text_hash("|".join(identifiers)), vector)
    store.save_derived("researcher", derived, encoder)
    return publication_vectors, researcher_vectors


def print_statistics(store):
    print("Embeddings database:", store.path, "(" + format(store.size_megabytes(), ".2f") + " MB)")
    print("type | model | revision | count | oldest | newest")
    for row in store.statistics():
        print(" | ".join(str(value) for value in row))
    print("Last runs: date | type | computed | reused | removed | total in database")
    for row in store.recent_runs():
        print(" | ".join(str(value) for value in row))


def print_neighbours(store, arguments):
    model = ModelInfo()
    names = {}
    if os.path.exists(settings.RESEARCHERS_FILE):
        for researcher in load_researchers():
            names[researcher["id"]] = researcher["name"]
    calls_path = arguments.calls or latest_calls_csv()
    if calls_path:
        names.update(call_titles(calls_path))

    if arguments.researcher:
        query_type, query_id, target_type = "researcher", arguments.researcher, "call"
    else:
        query_type, query_id, target_type = "call", arguments.call, "researcher"
    neighbours = store.nearest(query_type, query_id, target_type, model, arguments.top)
    if not neighbours:
        print("No stored embedding for", query_type, query_id, "with", model.model_name)
        return
    print("Closest", target_type + "s", "to", names.get(query_id, query_id) + ":")
    for target_id, score in neighbours:
        print(format(score, ".3f"), "|", target_id, "|", names.get(target_id, ""))


def cleanup(store, encoder, calls, max_age_days):
    removed = store.remove_missing("call", set(call["id"] for call in calls), encoder)
    removed += store.remove_older_than(max_age_days)
    store.log_run("cleanup", encoder, 0, 0, removed)
    log.info("Cleanup: %d embeddings removed", removed)


def run_matching(arguments, store, encoder):
    researchers = get_researchers(arguments)
    calls_path = arguments.calls or latest_calls_csv()
    if calls_path is None:
        log.error("No calls CSV found in %s: run main.py first", settings.CALLS_DIR)
        return
    calls = load_calls(calls_path, arguments.category)
    if not calls:
        log.error("No open call in %s", calls_path)
        return

    publication_vectors, researcher_vectors = embed_researchers(researchers, store, encoder,
                                                                arguments.max_age_days)
    matched = [researcher for researcher in researchers if researcher["id"] in researcher_vectors]
    left_out = [researcher["name"] for researcher in researchers if researcher["id"] not in researcher_vectors]
    if left_out:
        log.info("Left out of the matching (no publication): %s", ", ".join(left_out))
    if not matched:
        log.error("No researcher with publications: nothing to match")
        return

    call_vectors = store.embed("call", [(call["id"], call["text"]) for call in calls], encoder,
                               arguments.max_age_days, chunked=True)
    if arguments.cleanup:
        cleanup(store, encoder, calls, arguments.max_age_days)

    researcher_matrix = np.vstack([researcher_vectors[researcher["id"]] for researcher in matched])
    call_matrix = np.vstack([call_vectors[call["id"]] for call in calls])
    scores = ranking.score_matrix(call_matrix, researcher_matrix)
    index = ranking.PublicationIndex(matched, publication_vectors)

    per_call = ranking.top_per_call(calls, matched, scores, call_matrix, index, arguments.top, arguments.threshold)
    per_researcher = ranking.top_per_researcher(calls, matched, scores, call_matrix, index, arguments.top,
                                                arguments.threshold)
    per_category = ranking.top_per_category(calls, matched, scores, arguments.top, arguments.threshold)
    ranking.write_rows(per_call, os.path.join(settings.DATA_DIR, PER_CALL_FILE), ranking.PER_CALL_COLUMNS)
    ranking.write_rows(per_researcher, os.path.join(settings.DATA_DIR, PER_RESEARCHER_FILE),
                       ranking.PER_RESEARCHER_COLUMNS)
    ranking.write_rows(per_category, os.path.join(settings.DATA_DIR, PER_CATEGORY_FILE),
                       ranking.PER_CATEGORY_COLUMNS)

    if not arguments.no_plot:
        axes, _ = projection.plot_embeddings(matched, researcher_matrix, call_matrix,
                                             os.path.join(settings.DATA_DIR, PCA_FIGURE_FILE))
        if axes:
            with open(os.path.join(settings.DATA_DIR, PCA_AXES_FILE), "w", encoding="utf-8") as file:
                file.write("\n".join(axes) + "\n")
            for line in axes:
                log.info(line)

    matched_calls = len(set(row["call_id"] for row in per_call))
    print()
    print("Researchers matched:", len(matched), "/", len(researchers))
    print("Open calls:", len(calls), "| calls with at least one researcher above", arguments.threshold, ":",
          matched_calls)
    print("Results in", settings.DATA_DIR)
    print_statistics(store)


def main(argv=None, encoder=None):
    arguments = parse_arguments(argv)
    setup_logging(datetime.now().strftime("%Y-%m-%d_%H%M%S"))
    store = EmbeddingStore()
    try:
        if arguments.stats:
            print_statistics(store)
        elif arguments.researcher or arguments.call:
            print_neighbours(store, arguments)
        else:
            run_matching(arguments, store, encoder or SentenceEncoder())
    finally:
        store.close()


if __name__ == "__main__":
    main()
