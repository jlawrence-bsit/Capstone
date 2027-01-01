"""The choices of the filter dropdowns and the search (no database)."""
from sqlalchemy import column
from sqlalchemy.dialects import postgresql

from services.shared import filtering
from services.shared.search import matches, scorer, telling


def _sql(condition):
    return str(condition.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


def test_values_are_listed_once_whatever_their_capitals():
    choices = filtering.found("All Offices", {"MIS Office": 3, "mis office": 1, "Registrar": 0, "": 2}, blank="No Office")
    assert choices == [("", "All Offices"), ("MIS Office", "MIS Office", 4), ("Registrar", "Registrar", 0), ("none", "No Office", 2)]


def test_names_that_differ_only_in_capitals_or_spaces_are_one_choice():
    choices = filtering.found("All", {"IRENE PINEDA": 12, "Irene  Pineda ": 3, "Irene P. Pineda": 1}, "irene pineda")
    assert choices == [("", "All"), ("Irene P. Pineda", "Irene P. Pineda", 1), ("IRENE PINEDA", "IRENE PINEDA", 15)]
    assert filtering.listed("All", {"Open": "Open"}, {"OPEN": 2, "open ": 1})[1] == ("Open", "Open", 3)
    assert "irene pineda" in _sql(filtering.equals(column("name"), "IRENE  Pineda"))


def test_the_blank_choice_needs_a_value_to_choose_from():
    assert filtering.found("All Locations", {"": 5}, blank="No Location") == [("", "All Locations")]


def test_a_chosen_value_stays_in_the_list():
    assert filtering.found("All Offices", {"Registrar": 1}, "Gone")[-1] == ("Gone", "Gone", 0)
    assert filtering.found("All Offices", {"Registrar": 1}, "registrar") == [("", "All Offices"), ("Registrar", "Registrar", 1)]


def test_fixed_choices_show_zero_when_nothing_matches():
    options = {"status": filtering.listed("All Statuses", {"due": "Due", "ok": "Up to Date"}, {"due": 2})}
    assert options["status"] == [("", "All Statuses"), ("due", "Due", 2), ("ok", "Up to Date", 0)]
    assert filtering.numbers(options) == {"status": {"due": 2, "ok": 0}}


def test_a_filter_can_have_several_choices():
    from werkzeug.datastructures import MultiDict
    assert filtering.picks("1||3") == ["1", "3"] and filtering.picks("A | B") == ["A | B"] and filtering.picks(None) == []
    args = MultiDict([("lab", "1||3||x||1"), ("lab", "7"), ("served", "students||nobody")])
    assert filtering.picked(args, "lab", filtering.is_id) == "1||3||7"  # each once; what is not a number is left out
    assert filtering.picked(args, "served", {"STUDENTS": "", "EMPLOYEES": ""}, read=str.upper) == "STUDENTS"
    assert filtering.picked(args, "office") == "" and filtering.picked({"office": "MIS"}, "office") == "MIS"
    sql = _sql(filtering.equals(column("name"), "MIS Office||none"))
    assert " OR " in sql and "'mis office'" in sql and "coalesce" in sql
    options = [("", "All"), ("1", "Laboratory 1", 4), ("3", "Laboratory 3", 2)]
    assert filtering.names(options, "3||1||9") == "Laboratory 3, Laboratory 1, 9" and filtering.words("A||B") == "A, B"
    assert [choice[0] for choice in filtering.found("All", {"A": 1}, "a||Gone||Lost")] == ["", "A", "Gone", "Lost"]


def test_every_word_of_a_search_must_match():
    sql = _sql(matches("acer 50%", column("name"), column("code")))
    assert sql.count("ILIKE") == 4 and " AND " in sql and "acer" in sql and "acer 50" not in sql
    assert "50\\" in sql.replace("\\\\", "\\")  # % typed by the user is not a wildcard


def test_the_words_as_typed_are_found_first_then_any_of_them():
    score = scorer("Floor CPU", ["floor mounted (4.0hp)", "cpu (acer)", "printer"])
    assert [score(text) for text in ("floor mounted (4.0hp)", "cpu (acer)", "printer", "cpu on the floor")] == [1, 1, 0, 2]
    score = scorer("laboratory 1", ["laboratory 1", "laboratory 2"])
    assert score("laboratory 1") and not score("laboratory 2")  # a record has the words as they are typed
    score = scorer("cpu and 2", ["cpu", "printer and scanner 2"])
    assert score("cpu") == 1 and not score("printer and scanner 2")  # "and" and "2" alone find nothing
    assert telling(["and", "2"]) == ["and", "2"] and scorer("", [""])("") == 1
