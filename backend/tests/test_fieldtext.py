"""How team texts are read. TESTER is the list an independent tester wrote on 2026-12-27, with the answer a
person would expect: 42 of these 101 were read wrongly at the time. Third value: does the text also report a
sick person who is NOT at one of the SICK doors (so a case of their own is needed)?"""

import time

import pytest

from ringfence import fieldtext

TESTER = [
("DONE 14 15",{"done":[14,15]},0),("done 14,15,16",{"done":[14,15,16]},0),("DONE 14, 15 and 16, LOCKED 17",{"done":[14,15,16],"locked":[17]},0),
("DONE14",{"done":[14]},0),("DONE14,15 LOCKED16",{"done":[14,15],"locked":[16]},0),("done:14/15/16",{"done":[14,15,16]},0),("DONE 14-16",{"done":[14,15,16]},0),("DONE 14 to 16",{"done":[14,15,16]},0),
("14 done 15 locked",{"done":[14],"locked":[15]},0),("14 15 done, 16 locked",{"done":[14,15],"locked":[16]},0),("Building 14 done. Building 15 locked.",{"done":[14],"locked":[15]},0),
("DONE 14 at 10:30",{"done":[14]},0),("DONE 14 at 9 am",{"done":[14]},0),("DONE 14 on 12/3",{"done":[14]},0),("Today 26 Dec: DONE 14 15",{"done":[14,15]},0),("DONE 14, call me 0841234567",{"done":[14]},0),("DONE 14 call me on 84 123 4567",{"done":[14]},0),
("DONE 14 15 kits left 20",{"done":[14,15]},0),("DONE 14, 20 kits left",{"done":[14]},0),("DONE 14 used 3 kits",{"done":[14]},0),("DONE 14 4 people in house",{"done":[14]},0),("DONE 14 200 m from the market",{"done":[14]},0),("DONE 14, 200 m from market",{"done":[14]},0),
("NOT DONE 14",{},0),("14 not done yet",{},0),("we have not done 14",{},0),("DONE 14 but not 15",{"done":[14]},0),("I did not go to 15. DONE 14",{"done":[14]},0),("DONE all except 14",{},0),
("nobody home at 14",{"locked":[14]},0),("Visited 14 and 15, all ok",{"done":[14,15]},0),("finished 14 15",{"done":[14,15]},0),
("SICK 14 boy 5",{"sick":[14]},0),("SICK 14, boy 5 years diarrhoea",{"sick":[14]},0),("sick child in 14, 5 yrs, watery diarrhoea",{"sick":[14]},0),("child sick at 14",{"sick":[14]},0),("14 sick child 3 years diarrhoea",{"sick":[14]},0),("SICK 14 and 15, both diarrhoea",{"sick":[14,15]},0),
("SICK 14 child 5 diarrhoea, DONE 15",{"sick":[14],"done":[15]},0),("DONE 15 SICK 14 child 5 diarrhoea",{"sick":[14],"done":[15]},0),("SICK 14. Child 5 years watery diarrhoea",{"sick":[14]},0),("SICK 14\nchild 5y watery diarrhoea",{"sick":[14]},0),
("DONE 14 child 5y diarrhoea",{"done":[14]},1),("DONE 14 baby 8 months diarrhoea",{"done":[14]},1),("DONE 14, 6 year old girl with diarrhoea at 15",{"done":[14]},1),("DONE 14 girl 5 vomiting and diarrhoea",{"done":[14]},1),
("SICK woman 32 years at 14",{"sick":[14]},0),("a sick woman 32 at building 14",{"sick":[14]},0),("Two sick at 14",{"sick":[14]},0),("nobody sick at 14",{},0),("no one sick, DONE 14",{"done":[14]},0),("DONE 14 no diarrhoea",{"done":[14]},0),("DONE 14, no sick people",{"done":[14]},0),("Child 5 years no longer has diarrhoea",{},0),("child has stopped vomiting, DONE 14",{"done":[14]},0),
("DONE 14 15 16 no diarrhoea but child 4 vomiting at 17",{"done":[14,15,16]},1),("Please help, child 5 diarrhoea near river",{},1),
("FEITO 14 15, FECHADO 16",{"done":[14,15],"locked":[16]},0),("feita 14",{"done":[14]},0),("DOENTE 14 criança 5 anos diarreia",{"sick":[14]},0),("casa 14 feita, casa 15 fechada",{"done":[14],"locked":[15]},0),("Não feito 14",{},0),("FEITO 14 às 10h30",{"done":[14]},0),("FEITO 14 criança de 5 com diarreia",{"done":[14]},1),("Ninguém tem diarreia, FEITO 14",{"done":[14]},0),("não tem diarreia",{},0),("Mulher 30 anos com diarreia na casa 14",{},1),("doente na casa 14",{"sick":[14]},0),
("FAIT 14 15, FERMÉ 16",{"done":[14,15],"locked":[16]},0),("Fait 14, enfant 5 ans diarrhée près du marché",{"done":[14]},1),("MALADE 14 enfant 5 ans",{"sick":[14]},0),("enfant malade au 14, diarrhée",{"sick":[14]},0),("Pas de diarrhée. FAIT 14",{"done":[14]},0),("il n'y a pas de diarrhée",{},0),("pas fait 14",{},0),("14 pas fait",{},0),("FAITS 14 15",{"done":[14,15]},0),("maison 14 fermée",{"locked":[14]},0),
("HECHO 14, CERRADO 15",{"done":[14],"locked":[15]},0),("no hecho 14",{},0),("ENFERMO 14 niño 5 años diarrea",{"sick":[14]},0),("HECHO 14 niño 5 años con diarrea",{"done":[14]},1),("no tiene diarrea",{},0),("no hay diarrea, HECHO 14",{"done":[14]},0),("Mujer 30 diarrea casa 14",{},1),
("KAMILI 14 15, IMEFUNGWA 16",{"done":[14,15],"locked":[16]},0),("MGONJWA 14 mtoto miaka 5 anaharisha",{"sick":[14]},0),("KAMILI 14 mtoto wa miaka 5 anaharisha",{"done":[14]},1),("hakuna kuhara, KAMILI 14",{"done":[14]},0),("Mtoto anahara nyumba 14",{},1),("mtoto miaka 5 anaendesha",{},1),("bado 14",{},0),("nyumba 14 imefungwa",{"locked":[14]},0),
("STOCK 20",{},0),("20 kits left, DONE 14",{"done":[14]},0),("HELP 14",{},0),("UNDO 14 DONE 15",{"undo":[14],"done":[15]},0),("DONE 14 15 UNDO 15",{"done":[14],"undo":[15]},0),("REFUSED 14 man 45 angry",{"refused":[14]},0),("DONE 14 (5 people), LOCKED 15",{"done":[14],"locked":[15]},0),("DONE 14 5 kits, 15 locked",{"done":[14],"locked":[15]},0),
]  # fmt: skip

# The failing texts of the tester's third report, word for word, with what a person reads in them
REPORTED = [
    ("DONE 7 at 10:30", {"done": [7]}, 0), ("FEITO 8 às 9h", {"done": [8]}, 0), ("DONE 12 but not 13", {"done": [12]}, 0),
    ("DONE 14 (4 people), LOCKED 15", {"done": [14], "locked": [15]}, 0), ("DONE 16 3 kits", {"done": [16]}, 0),
    ("no hecho 26", {}, 0), ("Today 26 Dec: DONE 11", {"done": [11]}, 0), ("DONE 1, 2 and 3", {"done": [1, 2, 3]}, 0),
    ("DONE4,5 LOCKED6", {"done": [4, 5], "locked": [6]}, 0), ("DONE 20. DONE 21 to 24", {"done": [20, 21, 22, 23, 24]}, 0),
    ("casa 46 feita, casa 47 fechada", {"done": [46], "locked": [47]}, 0), ("SICK woman 32 years at 27", {"sick": [27]}, 0),
    ("enfermo niño 5 años en casa 28", {"sick": [28]}, 0), ("mgonjwa mtoto miaka 5 nyumba 29", {"sick": [29]}, 0),
    ("child sick at home 14", {"sick": [14]}, 0), ("Mtoto anahara nyumba 31", {}, 1),
    ("SICK 18, boy 5 years watery diarrhoea", {"sick": [18]}, 0), ("SICK 19. Child 5 years watery diarrhoea", {"sick": [19]}, 0),
    ("child sick at 48, 3 years, diarrhoea and vomiting", {"sick": [48]}, 0), ("nobody sick at 17", {}, 0),
    ("não tem diarreia, FEITO 30", {"done": [30]}, 0), ("SICK 10, child 12 years vomiting", {"sick": [10]}, 0),
    # two sick people stay two
    ("SICK 18 boy 5 years diarrhoea, also a woman vomiting at the market", {"sick": [18]}, 1),
    ("SICK 18, boy 5 years diarrhoea, woman 40 vomiting near the well", {"sick": [18]}, 1),
    # a sick child without a door is a person, not nothing
    ("my child is sick near the market", {}, 1), ("SICK 14, DONE 14", {"sick": [14], "done": [14]}, 0), ("SICK 14 UNDO 14", {"undo": [14]}, 0),
]  # fmt: skip


@pytest.mark.parametrize(("text", "doors", "case"), TESTER + REPORTED)
def test_a_team_text_is_read_as_a_person_would_read_it(text, doors, case):
    got = fieldtext.parse(text)["actions"]
    assert {k: sorted(v) for k, v in got.items()} == {k: sorted(v) for k, v in doors.items()}
    own_case = (fieldtext.ill(text) and not fieldtext.has_doors(text)) or fieldtext.case_words(
        text, opened=got.get("sick", ())
    )
    assert bool(own_case) == bool(case), own_case


@pytest.mark.parametrize(
    ("text", "unsure"),
    [
        ("DONE 12 but not 13", [13]), ("DONE 7 at 10", [10]), ("DONE 14 15 locked", [15]), ("no hecho 26", [26]),
        ("DONE 14 15, 16 locked", []), ("DONE 14 at 10:30, 4 people", []), ("I went to 15. DONE 14", [15]),
    ],
)  # fmt: skip
def test_a_number_that_is_not_used_is_said_never_guessed(text, unsure):
    assert fieldtext.parse(text)["unsure"] == unsure


@pytest.mark.parametrize(("text", "left"), [("STOCK 12", 12), ("DONE 14 15 kits left 20", 20), ("20 kits left, DONE 14", 20), ("restam 7 kits", 7), ("KITS 9", 9), ("DONE 14 used 3 kits", None), ("DONE 16 3 kits", None)])  # fmt: skip
def test_kits_left_is_not_kits_used(text, left):
    assert fieldtext.parse(text)["stock_left"] == left


def test_words_about_a_sick_person_at_a_door_not_on_the_list_are_still_a_report():
    assert (
        fieldtext.case_words("SICK 999 child 3 years watery diarrhoea")
        == "SICK 999 child 3 years watery diarrhoea"
    )
    assert fieldtext.people("SICK 18. Child 5 years watery diarrhoea")[0] == {
        18: "SICK 18, Child 5 years watery diarrhoea"
    }


@pytest.mark.parametrize("text", ["9" * 5000, "DONE " + "1 " * 2500, "no " * 1600 + "diarrhoea", "call " * 1000, "sick " * 1000, "12-" * 1600, "a la " * 1000 + "9", "kits " * 1000])  # fmt: skip
def test_a_strange_text_is_read_fast(text):
    t = time.perf_counter()
    fieldtext.parse(text), fieldtext.case_words(text), fieldtext.ill(text)
    assert time.perf_counter() - t < 2
