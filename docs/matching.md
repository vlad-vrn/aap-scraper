# Matching appels à projets / chercheurs

Le dossier `matching/` relie les appels collectés par `main.py` aux chercheurs du DVRC dont les
travaux sont les plus proches. Il ne modifie aucun fichier existant : il lit le CSV produit par les
scrapers et écrit ses propres résultats dans `data/matching/`.

## 1. Schéma du traitement de la donnée

```mermaid
flowchart TD
    A["Site ESILV<br/>page Corps professoral"] -->|liste des chercheurs<br/>avec un profil DVRC| B["matching/researchers.py"]
    H["API HAL"] -->|publications depuis 2015<br/>titre, mots-clés, résumé| B
    B --> R[("data/matching/researchers.json")]

    S["main.py (scrapers)"] --> C[("data/output/aap_date.csv")]
    C -->|appels ouverts| L["matching/calls.py<br/>titre + résumé + texte page + texte PDF"]

    R --> P["Texte d'une publication<br/>titre + mots-clés + début du résumé"]
    P --> E1["Modèle d'embeddings<br/>1 vecteur de 384 dimensions par publication"]
    E1 --> V1["Vecteur chercheur<br/>moyenne de ses publications"]

    L --> K["Découpage en morceaux de 100 mots"]
    K --> E2["Modèle d'embeddings<br/>1 vecteur par morceau"]
    E2 --> V2["Vecteur appel<br/>moyenne de ses morceaux"]

    V1 --> DB[("data/matching/embeddings.db<br/>SQLite : vecteurs + modèle + version + date")]
    V2 --> DB
    E1 --> DB

    DB --> M["Matrice des similarités cosinus<br/>appels x chercheurs"]
    M --> T1["top_par_appel.csv"]
    M --> T2["top_par_chercheur.csv"]
    M --> T3["top_par_categorie.csv"]
    DB --> X["ACP 2D<br/>acp_chercheurs.png + acp_axes.txt"]
```

| Étape | Entrée | Traitement | Sortie |
|---|---|---|---|
| Profils chercheurs | Page Corps professoral de l'ESILV, API HAL | Liste des chercheurs qui ont un profil DVRC, puis leurs publications HAL depuis 2015. En cas d'homonyme, on garde en priorité les publications affiliées au Pôle Léonard de Vinci | `researchers.json` |
| Appels | Dernier `data/output/aap_*.csv` | On garde les appels ouverts (statut différent de clos, date limite non passée). Le texte d'un appel = titre + résumé + texte de la page + texte des PDF | Liste des appels en mémoire |
| Embeddings des publications | Titre + mots-clés + 80 premiers mots du résumé | Encodage par le modèle | 1 vecteur par publication |
| Embedding d'un chercheur | Vecteurs de ses publications | Moyenne, puis normalisation | 1 vecteur par chercheur |
| Embedding d'un appel | Texte complet de l'appel | Découpage en morceaux de 100 mots (20 au maximum), encodage de chaque morceau, moyenne, normalisation | 1 vecteur par appel |
| Stockage | Tous les vecteurs | Enregistrés une seule fois avec le nom du modèle, sa version et la date | `embeddings.db` |
| Matching | Vecteurs appels et chercheurs | Similarité cosinus, seuil, classements | 3 fichiers CSV |
| Vérification | Vecteurs chercheurs (et appels) | ACP en 2 dimensions | Figure + description des axes |

## 2. Ce qui est mis en valeur

Le matching ne compare pas des mots-clés entre eux. Chaque texte est transformé en un vecteur qui
représente son sens, et deux textes sont proches si leurs vecteurs le sont, même s'ils n'ont aucun
mot en commun ou s'ils ne sont pas dans la même langue.

* Un chercheur est représenté par la moyenne des vecteurs de ses publications. Chaque publication
  compte autant, donc un chercheur qui publie sur deux thèmes se retrouve entre les deux.
* Un appel est représenté par la moyenne des vecteurs de ses morceaux de texte. Le modèle ne lit que
  128 tokens à la fois, d'où le découpage : sans lui, seul le début de l'appel serait pris en compte.
* Les mots-clés HAL ne servent pas au score. Ils servent seulement à décrire les groupes sur la
  figure de l'ACP.
* Pour expliquer un match, on donne la publication du chercheur la plus proche de l'appel
  (colonne `closest_publication`).

## 3. Le modèle d'embeddings

| | |
|---|---|
| Nom | `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` |
| Révision utilisée | `main` (réglable dans `matching/settings.py`, champ `MODEL_REVISION`) |
| Bibliothèque | sentence-transformers (la version est enregistrée avec chaque vecteur) |
| Dimension des vecteurs | 384 |
| Longueur maximale lue | 128 tokens |
| Architecture | Transformer de type BERT (`BertModel`), 12 couches |
| Modèle de base | Multilingual MiniLM L12 H384 (Microsoft) : version distillée, donc plus petite, d'un transformer, avec le même tokenizer que XLM-R |
| Langues | Multilingue, dont le français et l'anglais |
| Similarité | Cosinus (les vecteurs sont normalisés, donc le cosinus est un simple produit scalaire) |
| Matériel | Tourne sur le processeur d'un ordinateur portable, environ 470 Mo à télécharger la première fois |

Pourquoi ce modèle :

* il est open source et tourne sur un laptop, comme demandé dans le cahier des charges ;
* il est multilingue : les appels Horizon Europe sont en anglais, ceux de l'ANR et de la Région en
  français, et beaucoup de publications sont en anglais ;
* il est entraîné pour produire un vecteur par phrase ou par paragraphe (approche Sentence-BERT), ce
  qui correspond exactement à notre besoin de comparer des textes.

Pistes pour le remplacer : un modèle spécialisé dans les textes scientifiques (SPECTER2, mais en
anglais seulement) ou un modèle multilingue plus récent qui lit des textes plus longs. Pour changer
de modèle, il suffit de modifier `MODEL_NAME` dans `matching/settings.py`. Les anciens vecteurs
restent dans la base (le modèle fait partie de la clé), ce qui permet de comparer les deux modèles
sur les mêmes données.

## 4. Stockage des embeddings

Base SQLite `data/matching/embeddings.db`, séparée de la base du groupe pour ne pas toucher à son
schéma. Les deux tables pourront y être reprises telles quelles.

Table `embeddings` :

| Colonne | Contenu |
|---|---|
| `entity_type` | `publication`, `researcher` ou `call` |
| `entity_id` | identifiant du chercheur (slug du profil DVRC), de la publication (`chercheur:hash`) ou de l'appel (`source:source_id`, la même clé que celle prévue pour la base des appels) |
| `model_name`, `model_revision` | modèle qui a produit le vecteur |
| `library_version` | version de sentence-transformers |
| `dimension` | taille du vecteur (384) |
| `text_hash` | empreinte SHA-256 du texte encodé |
| `created_at` | date du calcul |
| `vector` | le vecteur lui-même, en BLOB (384 nombres float32, soit 1 536 octets) |

Clé primaire : (`entity_type`, `entity_id`, `model_name`, `model_revision`).

Un vecteur est recalculé seulement si le texte a changé (empreinte différente), s'il est plus vieux
que `MAX_EMBEDDING_AGE_DAYS` (180 jours par défaut) ou s'il n'existe pas pour le modèle courant.
Sinon il est relu dans la base : la deuxième exécution sur les mêmes données ne recalcule rien.

Table `embedding_runs` (statistiques) : à chaque exécution et pour chaque type, le nombre de vecteurs
calculés, réutilisés, supprimés, et le nombre total dans la base. Elle permet de suivre la croissance
de la base.

Nettoyage (`--cleanup`) : supprime les vecteurs des appels qui ne sont plus ouverts et tous les
vecteurs plus vieux que `--max-age-days`.

Recherche des plus proches voisins : `--researcher` et `--call` interrogent directement la base,
sans recharger le modèle. À notre échelle (quelques milliers de vecteurs), un calcul exhaustif suffit ;
au-delà, l'extension `sqlite-vec` ajoute un index vectoriel à SQLite.

## 5. Les classements

Le score est la similarité cosinus entre le vecteur d'un appel et celui d'un chercheur. Un match
n'est gardé que s'il dépasse le seuil (`--threshold`, 0,40 par défaut), ce qui évite de proposer un
chercheur « faute de mieux ».

| Fichier | Question à laquelle il répond |
|---|---|
| `top_par_appel.csv` | Pour cet appel, quels chercheurs prévenir ? |
| `top_par_chercheur.csv` | Pour ce chercheur, quels appels mettre dans sa newsletter ? |
| `top_par_categorie.csv` | Pour un financeur (ou un type d'appel), quels chercheurs sont les plus concernés, et par quel appel ? |

La catégorie est par défaut le financeur (`funder`). On peut prendre le type d'appel ou la source avec
`--category call_type` ou `--category source`.

## 6. Vérifier l'encodage avec l'ACP

`acp_chercheurs.png` projette les vecteurs des chercheurs sur les deux premiers axes d'une ACP. Les
couleurs correspondent au département, et la légende donne les mots-clés les plus fréquents de chaque
département. Les appels sont projetés dans le même plan (croix grises).

Si le modèle encode bien les thématiques, les chercheurs d'un même domaine doivent être proches et les
appels doivent tomber près des chercheurs concernés.

`acp_axes.txt` décrit chaque axe : les chercheurs aux deux extrémités, avec leurs mots-clés. On voit
ainsi quelle opposition thématique chaque axe capte.

## 7. Lancer

```bash
pip install -r requirements.txt -r matching/requirements.txt

python main.py                                   # collecte des appels (si pas déjà fait)
python -m matching.researchers --max 5           # test : profils de 5 chercheurs
python -m matching.run --refresh-researchers     # profils complets + matching
python -m matching.run --researchers-from chemin/vers/chercheurs.json   # profils importés d'un fichier existant
python -m matching.run                           # matching avec les profils déjà téléchargés
python -m matching.run --top 5 --threshold 0.35 --category call_type
python -m matching.run --cleanup                 # matching + nettoyage de la base
python -m matching.run --stats                   # statistiques de la base des embeddings
python -m matching.run --researcher nicolas-travers
python -m matching.run --call anr:<source_id>
```

Toutes les commandes se lancent depuis la racine du dépôt. Les résultats sont dans `data/matching/`
et les logs dans `logs/matching_<date>.log`.

## 8. Limites connues

* Depuis fin novembre 2026, la page Corps professoral de l'ESILV ne contient plus la liste des
  enseignants dans son HTML : `--refresh-researchers` ne trouve alors aucun chercheur. En attendant
  une nouvelle source pour la liste, on importe un fichier de profils déjà construit avec
  `--researchers-from`.
* Les profils ne viennent que de HAL : un chercheur qui y dépose peu a un profil pauvre, et un
  chercheur sans publication est écarté du matching (il est listé dans les logs).
* La recherche HAL se fait sur le nom exact : une autre écriture du nom fait manquer des publications.
* Seuls les chercheurs de l'ESILV sont pris en compte pour l'instant, pas ceux de l'EMLV.
* La moyenne des morceaux dilue un appel qui couvre plusieurs thèmes. Une alternative est de garder
  le meilleur score parmi les morceaux.
* Le seuil de 0,40 est un point de départ : il faudra le régler avec les validations du chargé de
  partenariats.
* L'éligibilité n'est pas encore vérifiée : elle dépend de l'extraction des champs
  (`extraction/field_extractor.py`).
