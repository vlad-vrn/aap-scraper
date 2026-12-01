import logging
from collections import Counter

import numpy as np

log = logging.getLogger(__name__)

MISSING_DEPARTMENT = "non renseigné"


def department_of(researcher):
    return researcher.get("department") or MISSING_DEPARTMENT


def department_keywords(researchers, count=3):
    counters = {}
    for researcher in researchers:
        department = department_of(researcher)
        if department not in counters:
            counters[department] = Counter()
        counters[department].update(researcher.get("keywords", []))
    keywords = {}
    for department, counter in counters.items():
        keywords[department] = [keyword for keyword, _ in counter.most_common(count)]
    return keywords


def describe_axes(researchers, coordinates, count=3):
    lines = []
    for axis in range(coordinates.shape[1]):
        order = np.argsort(coordinates[:, axis])
        for side, positions in (("négatif", order[:count]), ("positif", order[::-1][:count])):
            names = []
            for position in positions:
                researcher = researchers[position]
                keywords = ", ".join(researcher.get("keywords", [])[:3])
                if keywords:
                    names.append(researcher["name"] + " (" + keywords + ")")
                else:
                    names.append(researcher["name"])
            lines.append("Axe " + str(axis + 1) + ", côté " + side + " : " + " ; ".join(names))
    return lines


def plot_embeddings(researchers, researcher_matrix, call_matrix, path):
    if len(researchers) < 3:
        log.warning("PCA skipped: at least 3 researchers are needed")
        return [], None

    from sklearn.decomposition import PCA
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    pca = PCA(n_components=2)
    coordinates = pca.fit_transform(researcher_matrix)
    keywords = department_keywords(researchers)
    departments = [department_of(researcher) for researcher in researchers]

    figure, axes = plt.subplots(figsize=(13, 9))
    if call_matrix is not None and len(call_matrix):
        call_coordinates = pca.transform(call_matrix)
        axes.scatter(call_coordinates[:, 0], call_coordinates[:, 1], marker="x", s=18, color="lightgray",
                     label="appels à projets")
    for department in sorted(set(departments)):
        positions = [i for i, value in enumerate(departments) if value == department]
        label = department
        if keywords.get(department):
            label = department + " : " + ", ".join(keywords[department])
        axes.scatter(coordinates[positions, 0], coordinates[positions, 1], s=55, label=label)
    for position, researcher in enumerate(researchers):
        axes.annotate(researcher["name"], coordinates[position], fontsize=7,
                      xytext=(3, 3), textcoords="offset points")

    variance = pca.explained_variance_ratio_
    axes.set_xlabel("Axe 1 (" + format(variance[0], ".0%") + " de la variance)")
    axes.set_ylabel("Axe 2 (" + format(variance[1], ".0%") + " de la variance)")
    axes.set_title("ACP des embeddings des chercheurs (appels projetés dans le même plan)")
    axes.legend(fontsize=8, loc="best")
    figure.tight_layout()
    figure.savefig(path, dpi=150)
    plt.close(figure)
    log.info("PCA figure saved in %s", path)
    return describe_axes(researchers, coordinates), variance
