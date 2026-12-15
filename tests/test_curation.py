"""Tests of the "others" track curation (zapada.separation.curation): the reference cases and the by-ear facts
(a band work and a tango work)."""
import numpy as np
import pytest

from zapada.separation import curation as cs

# Names of the instrument catalog (a fixed copy, so the tests do not depend on the catalog files).
CATALOG_NAMES = frozenset(["10-hole diatonic harmonica", "12-hole chromatic harmonica", "12-string guitar",
                           "16-hole chromatic harmonica", "4-string bass", "5-string banjo", "5-string bass",
                           "6-string bass", "7-string guitar", "Accordion, Stradella bass",
                           "Accordion, piano side", "Alto saxophone", "Bandoneon", "Baritone",
                           "Baritone saxophone", "Baritone ukulele", "Bass clarinet", "Bass trombone",
                           "Bass voice", "Bassoon", "Bombo legüero", "Bongos", "Button accordion", "Cavaquinho",
                           "Cello", "Charango", "Choir", "Clarinet in B flat", "Congas", "Contralto",
                           "Double bass", "Drum kit", "English horn", "Euphonium", "Flugelhorn", "Flute",
                           "French horn in F", "Fretless bass", "Glockenspiel",
                           "Guiro, maracas, claves and cowbell", "Guitar", "Harp", "Harpsichord",
                           "Irish bouzouki", "Mandolin", "Marimba", "Melodica", "Mezzo-soprano", "Oboe",
                           "Orchestral timpani", "Organ", "Peruvian cajon", "Piano", "Piccolo", "Quena", "Roll",
                           "Soprano", "Soprano recorder", "Soprano saxophone", "Staff", "Synthesizer",
                           "Tablature", "Tenor", "Tenor saxophone", "Tenor trombone", "Timbales",
                           "Trumpet in B flat", "Trumpet in C", "Tuba", "Ukulele", "Venezuelan four",
                           "Vibraphone", "Viola", "Violin", "Xylophone"])
CATALOG_FAMILIES = frozenset(["bowed", "brass", "fretted", "generic", "harmonica", "keyboard", "percussion", "voice",
                              "woodwind"])


def make_head(key, band, level_db=-5.0, active_pct=50.0):
    stem, head = key.split("/")
    return cs.Head(key, head, stem, level_db, -20.0, band, None, active_pct * 3, active_pct)


def random_band(seed, low, high, frames=120):
    rng = np.random.default_rng(seed)
    band = np.zeros((frames, cs.BAND_COUNT), dtype=np.float32)
    band[:, low:high] = rng.random((frames, high - low)) + 0.2
    return band


def test_taxonomy_has_the_53_heads_and_consistent_parents():
    assert len(cs.TAXONOMY) == 53
    for head, entry in cs.TAXONOMY.items():
        assert entry.family in cs.FAMILY_NAMES
        assert entry.parent is None or cs.TAXONOMY[entry.parent].is_family
        assert head not in cs.ancestors(head)
    assert cs.ancestors("violin") == ["bowed_strings", "strings"]
    assert cs.ancestors("trumpet") == ["brass", "wind"]


def test_taxonomy_names_exist_in_app_catalog():
    assert set(cs.FAMILY_NAMES) == CATALOG_FAMILIES
    for entry in cs.TAXONOMY.values():
        assert entry.catalog is None or entry.catalog in CATALOG_NAMES, entry.catalog
    for ambiguity in cs.AMBIGUOUS.values():
        assert ambiguity["candidates"]


def test_empty_by_level_and_by_active_time():
    th = cs.Thresholds()
    assert cs.empty_reason(make_head("other/oboe", None, level_db=-18.0), th)
    assert cs.empty_reason(make_head("other/oboe", None, level_db=-10.0, active_pct=1.0), th)
    assert cs.empty_reason(make_head("other/oboe", None, level_db=-10.0, active_pct=20.0), th) is None


def test_active_stats_counts_frames_above_floor():
    rms = np.array([-60.0, -30.0, -30.0, -10.0])
    seconds, pct = cs.active_stats(rms, -40.0)
    assert abs(seconds - 0.3) < 1e-9 and pct == 75.0


def test_similarity_ignores_gain_and_separates_disjoint_bands():
    a = random_band(1, 0, 20)
    assert abs(cs.band_similarity(a, a * 0.1) - 1.0) < 1e-6
    assert cs.band_similarity(a, random_band(2, 20, 40)) < 0.01


def test_clustering_uses_average_linkage():
    keys = ["a", "b", "c", "d"]
    pairs = {("a", "b"): 0.95, ("a", "c"): 0.2, ("a", "d"): 0.1, ("b", "c"): 0.3, ("b", "d"): 0.1, ("c", "d"): 0.9}
    matrix = {**pairs, **{(y, x): v for (x, y), v in pairs.items()}}
    assert cs.cluster_by_similarity(keys, matrix, 0.85) == [["a", "b"], ["c", "d"]]
    assert len(cs.cluster_by_similarity(keys, matrix, 0.99)) == 4


def test_cluster_is_named_by_most_specific_head():
    band = random_band(3, 0, 40)
    heads = {k: make_head(k, band, lv)
             for k, lv in [("other/strings", -4.0), ("other/bowed_strings", -4.5), ("other/violin", -5.0)]}
    matrix = cs.similarity_matrix(list(heads), {k: h.band for k, h in heads.items()})
    assert cs.name_cluster(list(heads), heads, matrix) == "other/violin"
    only_families = {k: heads[k] for k in ("other/strings", "other/bowed_strings")}
    assert cs.name_cluster(list(only_families), only_families, matrix) == "other/bowed_strings"


def test_accordion_is_always_doubtful_and_mixed_cluster_adds_candidates():
    band = random_band(4, 0, 40)
    heads = {k: make_head(k, band) for k in ("other/accordion", "other/keys", "other/organ")}
    alone = cs.assess_doubt(["other/accordion"], "other/accordion", heads)
    assert alone["name"] == "Accordion or bandoneon (doubtful)"
    assert "Bandoneon" in alone["candidates"] and "Concertina" in alone["candidates"]
    mixed = cs.assess_doubt(list(heads), "other/accordion", heads)
    assert "Organ" in mixed["candidates"] and mixed["mixed_with"]
    assert alone["question"] == cs.DoubtQuestion("ambiguous-head", "accordion")
    assert mixed["question"] == cs.DoubtQuestion("ambiguous-head", "accordion", tuple(mixed["mixed_with"]))
    assert cs.parse_question(mixed["question"].to_dict()) == mixed["question"]


def test_a_non_ambiguous_head_mixed_with_other_families_asks_which_one_it_is():
    band = random_band(4, 0, 40)
    heads = {k: make_head(k, band) for k in ("other/saxophone", "other/keys", "other/organ")}
    doubt = cs.assess_doubt(list(heads), "other/saxophone", heads)
    assert doubt["name"] == "Saxophone (doubtful)" and doubt["candidates"] == ["Saxophone", "Organ"]
    assert doubt["question"].kind == "indistinguishable-head" and doubt["question"].head == "saxophone"
    assert doubt["question"].mixed_with == tuple(doubt["mixed_with"])
    assert cs.parse_question(doubt["question"].to_dict()) == doubt["question"]


def test_questions_are_read_as_data_and_an_unknown_shape_is_an_error():
    parse = cs.parse_question
    assert parse(None) is None and parse({}) is None
    assert parse({"type": "text", "text": "hello"}) == cs.DoubtQuestion("text", text="hello")
    with pytest.raises(ValueError):
        parse("a sentence")
    with pytest.raises(ValueError):
        parse({"type": "nope"})


def test_related_heads_do_not_make_a_cluster_doubtful():
    band = random_band(5, 0, 40)
    heads = {k: make_head(k, band) for k in ("other/strings", "other/guitar", "other/electric-guitar")}
    assert cs.assess_doubt(list(heads), "other/electric-guitar", heads) is None
    bass = {k: make_head(k, band) for k in ("other/bass", "other/double-bass")}
    assert cs.assess_doubt(list(bass), "other/double-bass", bass)["mixed_with"] == ["bass"]


def test_explained_ratio_and_subdivision_measures():
    violin, cello = random_band(6, 20, 40), random_band(7, 0, 20)
    parent = violin + cello
    assert cs.explained_ratio(parent, [violin, cello]) > 0.99
    assert cs.explained_ratio(parent, [violin]) < 0.6
    th = cs.Thresholds()
    family = make_head("other/strings", parent)
    split = cs.propose_subdivision(family, parent, [("v", violin), ("c", cello)], th)
    assert split["explained"] > 0.99 and split["significant"] == ["v", "c"]
    single = cs.propose_subdivision(family, parent, [("v", violin)], th)
    assert single["explained"] < 0.6
    tiny = cs.propose_subdivision(family, parent, [("v", violin), ("c", cello * 0.01)], th)
    assert tiny["minor"] == ["c"] and tiny["significant"] == ["v"]
    # The split is not decided here: it is read later with the person's threshold (zapada.separation.grouping).
    assert "suggested" not in split


def test_curate_splits_strings_and_merges_redundant_heads():
    violin, cello = random_band(8, 20, 40), random_band(9, 0, 20)
    heads = {
        "other/strings": make_head("other/strings", violin + cello, -4.0),
        "other/violin": make_head("other/violin", violin, -6.0),
        "other/cello": make_head("other/cello", cello, -7.0),
        "other/flute": make_head("other/flute", random_band(10, 30, 40), -30.0),
    }
    result = cs.curate(heads)
    assert [d["key"] for d in result["discarded"]] == ["other/flute"]
    unit = result["units"][0]
    assert (unit["kind"], unit["group_kind"], unit["name"]) == ("group", "family", "Strings")
    assert unit["subdivision"]["explained"] > 0.99
    assert sorted(child["name"] for child in unit["children"]) == ["Cello", "Violin"]
    assert all(child["kind"] == "track" and child["children"] == [] for child in unit["children"])


def winds_heads(**levels: float) -> dict:
    """Winds with Brass (trumpet and trombone) and Woodwinds (saxophone and flute), each in its own bands."""
    trumpet, trombone = random_band(30, 0, 10), random_band(31, 10, 20)
    saxophone, flute = random_band(32, 20, 30), random_band(33, 30, 40)
    bands = {"wind": trumpet + trombone + saxophone + flute, "brass": trumpet + trombone,
             "woodwind": saxophone + flute, "trumpet": trumpet, "trombone": trombone, "saxophone": saxophone,
             "flute": flute}
    defaults = {"wind": -3.0, "brass": -4.0, "woodwind": -4.5, "trumpet": -6.0, "trombone": -6.5, "saxophone": -7.0,
                "flute": -7.5}
    return {f"other/{head}": make_head(f"other/{head}", band, levels.get(head, defaults[head]))
            for head, band in bands.items()}


def shape(node):
    return node["name"], [shape(child) for child in node["children"]]


def test_winds_keeps_brass_and_woodwinds_as_its_children_each_with_its_members_nested():
    """R3: Trumpet is under Brass, never beside it. Winds is written with its 2 families and how much they explain of
    it: the reading replaces it by them or keeps it as one track (decision 6, tests/test_track_groups.py)."""
    result = cs.curate(winds_heads())
    assert [shape(unit) for unit in result["units"]] == [
        ("Winds", [("Brass", [("Trumpet", []), ("Trombone", [])]), ("Woodwinds", [("Saxophone", []), ("Flute", [])])])]
    keys = [node["key"] for node in cs.iterate_tracks(result["units"])]
    assert len(keys) == len(set(keys)) == 7 and not result["discarded"]
    winds = result["units"][0]
    assert winds["subdivision"]["explained"] > 0.99
    assert set(winds["subdivision"]["shares"]) == {"other/brass", "other/woodwind"}


def test_a_winds_head_with_one_empty_family_keeps_the_other_one_as_its_only_child():
    heads = winds_heads(woodwind=-40.0, saxophone=-40.0, flute=-40.0)
    result = cs.curate(heads)
    assert [shape(unit) for unit in result["units"]] == [("Winds", [("Brass", [("Trumpet", []), ("Trombone", [])])])]
    gone = {item["key"]: item["kind"] for item in result["discarded"]}
    assert gone["other/woodwind"] == "empty" and "other/wind" not in gone


def test_a_family_nests_its_sub_families_and_their_members_under_them():
    """R3: Strings holds Bowed strings and Harp, and Violin is under Bowed strings, never beside it."""
    violin, cello, harp = random_band(34, 0, 12), random_band(35, 12, 24), random_band(36, 24, 40)
    bands = {"strings": violin + cello + harp, "bowed_strings": violin + cello, "violin": violin, "cello": cello,
             "harp": harp}
    levels = {"strings": -3.0, "bowed_strings": -4.0, "violin": -6.0, "cello": -6.5, "harp": -7.0}
    heads = {f"other/{head}": make_head(f"other/{head}", band, levels[head]) for head, band in bands.items()}
    result = cs.curate(heads)
    assert [shape(unit) for unit in result["units"]] == [
        ("Strings", [("Bowed strings", [("Violin", []), ("Cello", [])]), ("Harp", [])])]
    strings = result["units"][0]
    assert set(strings["subdivision"]["shares"]) == {"other/bowed_strings", "other/harp"}
    assert not result["discarded"]


def test_curate_single_child_shows_specific_name_with_family_alternative():
    band = random_band(11, 0, 40)
    heads = {k: make_head(k, band * g, lv) for k, g, lv in [("other/strings", 1.0, -4.0), ("other/violin", 0.9, -4.5)]}
    unit = cs.curate(heads)["units"][0]
    assert unit["kind"] == "track" and unit["name"] == "Violin" and unit["children"] == []
    assert unit["alternative_family"] == "Strings"


def test_containment_is_asymmetric():
    strong = random_band(12, 0, 40) + 1.0
    weak = strong * 0.2
    assert cs.containment(weak, strong) > 0.99
    assert cs.containment(strong, weak) < 0.3


def test_shadow_across_families_is_dropped_but_the_stronger_head_survives():
    organ = random_band(13, 0, 40) + 1.0
    heads = {
        "other/organ": make_head("other/organ", organ, -5.0),
        "other/accordion": make_head("other/accordion", organ * 0.3, -9.0),
    }
    result = cs.curate(heads)
    assert [u["head"] for u in result["units"]] == ["organ"]
    leak = result["discarded"][0]
    assert leak["kind"] == "leak" and leak["of"] == "other/organ" and leak["containment"] > 0.9


def test_equal_level_twins_are_not_shadows_and_siblings_keep_their_family():
    band = random_band(14, 0, 40) + 1.0
    twins = {"other/accordion": make_head("other/accordion", band, -3.1),
             "other/keys": make_head("other/keys", band, -3.0)}
    assert cs.find_shadow("other/accordion", twins, cs.Thresholds()) is None
    wind = {"other/wind": make_head("other/wind", band, -3.0),
            "other/trumpet": make_head("other/trumpet", band * 0.3, -9.0)}
    assert cs.find_shadow("other/trumpet", wind, cs.Thresholds()) is None


def test_distinct_quiet_head_is_not_a_shadow():
    loud = random_band(15, 0, 20)
    quiet = random_band(16, 20, 40) * 0.1
    heads = {"other/organ": make_head("other/organ", loud, -5.0),
             "other/harmonica": make_head("other/harmonica", quiet, -9.0)}
    assert cs.find_shadow("other/harmonica", heads, cs.Thresholds()) is None


def test_covered_heads_follow_the_sw_stems_the_curation_kept():
    covered = cs.covered_heads({"bass": -16.9, "piano": -22.9})
    assert {"bass", "double-bass", "piano", "digital-piano"} <= set(covered)
    assert "guitar" not in covered and "kick" not in covered
    assert covered["bass"] == {"stem": "bass", "level_db": -16.9}
    assert cs.covered_heads({"drums": -19.9}).keys() == {"drums", "kick", "snare", "hh", "toms"}


def test_content_of_a_covered_instrument_is_folded_not_discarded_nor_shown():
    heads = {
        "other/organ": make_head("other/organ", random_band(18, 20, 40), -5.0),
        "other/double-bass": make_head("other/double-bass", random_band(19, 0, 10), -8.0),
        "bass/double-bass": make_head("bass/double-bass", random_band(22, 0, 10), -4.0),
    }
    result = cs.curate(heads, covered=cs.covered_heads({"bass": -16.9}))
    names = {(t["stem"], t["head"]) for t in cs.iterate_tracks(result["units"])}
    assert names == {("other", "organ"), ("bass", "double-bass")}
    assert not [d for d in result["discarded"] if d["key"] == "other/double-bass"]
    (fold,) = result["folds"]
    assert fold["key"] == "other/double-bass" and fold["target"] == "bass" and fold["sw_level_db"] == -16.9


def test_alias_heads_of_a_covered_instrument_are_folded_once():
    band = random_band(20, 20, 40)
    heads = {
        "other/electric-guitar": make_head("other/electric-guitar", band, -9.4),
        "other/guitar": make_head("other/guitar", band, -9.5),
        "other/strings": make_head("other/strings", band * 1.1, -8.8),
        "other/organ": make_head("other/organ", random_band(21, 0, 15), -7.0),
    }
    result = cs.curate(heads, covered=cs.covered_heads({"guitar": -28.8}))
    assert [t["head"] for t in cs.iterate_tracks(result["units"])] == ["organ"]
    (fold,) = result["folds"]
    assert fold["target"] == "guitar" and fold["head"] in {"electric-guitar", "guitar"}
    assert len(fold["aliases"]) == 2 and not result["discarded"]


def test_empty_covered_heads_are_ignored_and_inaudible_stems_fold_nothing():
    band = random_band(23, 20, 40)
    heads = {
        "other/electric-guitar": make_head("other/electric-guitar", band, -22.0),
        "other/organ": make_head("other/organ", random_band(24, 0, 15), -7.0),
    }
    result = cs.curate(heads, covered=cs.covered_heads({"guitar": -28.8}))
    assert result["folds"] == []
    assert result["discarded"][0]["kind"] == "empty"
    loud = {"other/electric-guitar": make_head("other/electric-guitar", band, -9.4)}
    silent = cs.curate(loud, covered=cs.covered_heads({}))
    assert silent["folds"] == [] and [t["head"] for t in cs.iterate_tracks(silent["units"])] == ["electric-guitar"]




def test_harmonica_is_a_wind_leak_when_wind_is_louder_and_contains_it():
    """By-ear fact (band work): winds leak into the harmonica."""
    winds = random_band(30, 0, 40) + 1.0
    heads = {
        "other/wind": make_head("other/wind", winds, -5.0),
        "other/harmonica": make_head("other/harmonica", winds * 0.3, -9.0),
    }
    result = cs.curate(heads)
    leak = next(d for d in result["discarded"] if d["kind"] == "leak")
    assert leak["key"] == "other/harmonica" and leak["of"] == "other/wind"


def test_every_processed_head_ends_in_a_list_the_user_sees():
    """Invariant: no processed head disappears without being in units, folds or discarded."""
    band = random_band(31, 0, 40) + 1.0
    heads = {
        "other/organ": make_head("other/organ", band, -5.0),
        "other/accordion": make_head("other/accordion", band * 0.3, -9.0),
        "other/electric-guitar": make_head("other/electric-guitar", random_band(32, 0, 10), -9.0),
        "other/flute": make_head("other/flute", random_band(33, 30, 40), -30.0),
        "guitar/electric-guitar": make_head("guitar/electric-guitar", random_band(34, 0, 10), -4.0),
    }
    covered = cs.covered_heads({"guitar": -20.0})
    result = cs.curate(heads, covered=covered)
    shown = {track["key"] for track in cs.iterate_tracks(result["units"])}
    shown |= {fold["key"] for fold in result["folds"]}
    shown |= {d["key"] for d in result["discarded"]}
    shown |= {alias["key"] for track in cs.iterate_tracks(result["units"]) for alias in track["aliases"]}
    assert set(heads) - {"guitar/electric-guitar"} <= shown
