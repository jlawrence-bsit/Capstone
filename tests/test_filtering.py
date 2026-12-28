"""The choices of the filter dropdowns and the search (no database)."""
from sqlalchemy import column
from sqlalchemy.dialects import postgresql

from services import filtering
from services.search import matches


def _sql(condition):
    return str(condition.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


def test_values_are_listed_once_whatever_their_capitals():
    choices = filtering.found("All Offices", {"MIS Office": 3, "mis office": 1, "Registrar": 0, "": 2}, blank="No Office")
    assert choices == [("", "All Offices"), ("MIS Office", "MIS Office", 4), ("Registrar", "Registrar", 0), ("none", "No Office", 2)]


def test_the_blank_choice_needs_a_value_to_choose_from():
    assert filtering.found("All Locations", {"": 5}, blank="No Location") == [("", "All Locations")]


def test_a_chosen_value_stays_in_the_list():
    assert filtering.found("All Offices", {"Registrar": 1}, "Gone")[-1] == ("Gone", "Gone", 0)
    assert filtering.found("All Offices", {"Registrar": 1}, "registrar") == [("", "All Offices"), ("Registrar", "Registrar", 1)]


def test_fixed_choices_show_zero_when_nothing_matches():
    options = {"status": filtering.listed("All Statuses", {"due": "Due", "ok": "Up to Date"}, {"due": 2})}
    assert options["status"] == [("", "All Statuses"), ("due", "Due", 2), ("ok", "Up to Date", 0)]
    assert filtering.numbers(options) == {"status": {"due": 2, "ok": 0}}


def test_every_word_of_a_search_must_match():
    sql = _sql(matches("acer 50%", column("name"), column("code")))
    assert sql.count("ILIKE") == 4 and " AND " in sql and "acer" in sql and "acer 50" not in sql
    assert "50\\" in sql.replace("\\\\", "\\")  # % typed by the user is not a wildcard
