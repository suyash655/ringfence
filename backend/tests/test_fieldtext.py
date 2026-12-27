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


# The tester's second list (2026-12-27, round 4), written without seeing how the reader works on them: 65 of 86
# were fully right at the time. Third value: a door that MAY also be marked (a sick person named with a door).
# ASKED: the reader does not understand these, so the reply must name them.
TESTER_2 = [
    ('done 5 6 7 nobody home 8', {'done': [5, 6, 7], 'locked': [8]}, {}),
    ('Finished 12 and 13. 14 refused', {'done': [12, 13], 'refused': [14]}, {}),
    ('hi boss 9 ok 10 ok 11 locked', {'done': [9, 10], 'locked': [11]}, {}),
    ('DONE 3 . DONE 4 . the lady in 5 said come back tomorrow', {'done': [3, 4]}, {}),
    ('All houses from 18 to 22 done', {'done': [18, 19, 20, 21, 22]}, {}),
    ('completed 15,16, 17 was locked', {'done': [15, 16], 'locked': [17]}, {}),
    ('15 & 16 done, gate closed at 17', {'done': [15, 16], 'locked': [17]}, {}),
    ('done with 23, 3 kids there', {'done': [23]}, {}),
    ('SICK 6 grandmother very weak vomiting since 2 days', {'sick': [6]}, {}),
    ('house 12: two children with watery diarrhoea, 2 and 4 years', {}, {'sick': [12]}),
    ('man at 19 has rice water stool, send ambulance', {}, {'sick': [19]}),
    ('11 done. 12 done. 13 sick baby 9 months loose stools', {'done': [11, 12], 'sick': [13]}, {}),
    ('DONE 44 45 46 47 48 49 50 51', {'done': [44, 45, 46, 47, 48, 49, 50, 51]}, {}),
    ('done 10 to 14 except 12', {'done': [10, 11, 13, 14]}, {}),
    ('not finished 21 yet will go 4 pm', {}, {}),
    ('DONE 26 next house 27 tomorrow', {'done': [26]}, {}),
    ('Refused: 28, 29. Done: 30, 31', {'refused': [28, 29], 'done': [30, 31]}, {}),
    ('5 kits left done 52 53', {'done': [52, 53]}, {}),
    ('kits 12 done 54', {'done': [54]}, {}),
    ('the mother at 55 is sick but children ok', {'sick': [55]}, {}),
    ('everybody healthy at 56 done', {'done': [56]}, {}),
    ('undo 44 sorry wrong door, done 45', {'undo': [44], 'done': [45]}, {}),
    ('SICK 1 and also sick 2', {'sick': [1, 2]}, {}),
    ('team B day 2: done 3 4 5', {'done': [3, 4, 5]}, {}),
    ('we are 4 today, done 16 17', {'done': [16, 17]}, {}),
    ('door 8 locked door 9 locked door 10 done', {'locked': [8, 9], 'done': [10]}, {}),
    ('DONE 21.22.23', {'done': [21, 22, 23]}, {}),
    ('Ok done 29 30 pls send more kits, 2 left', {'done': [29, 30]}, {}),
    ('DONE 44 / LOCKED 45 / SICK 46 / STOCK 4', {'done': [44], 'locked': [45], 'sick': [46]}, {}),
    ('45 done 46 sick boy 10yrs vomiting + diarrhoea 47 locked', {'done': [45], 'sick': [46], 'locked': [47]}, {}),
    ('acabei 5 e 6', {'done': [5, 6]}, {}),
    ('casas 7, 8 e 9 prontas', {'done': [7, 8, 9]}, {}),
    ('10 feito 11 feito 12 ninguém em casa', {'done': [10, 11], 'locked': [12]}, {}),
    ('fechado 13, volto às 15', {'locked': [13]}, {}),
    ('na casa 14 a senhora está doente, vomita muito', {'sick': [14]}, {}),
    ('feito 16 e 17, faltam 3 casas', {'done': [16, 17]}, {}),
    ('recusaram na 18', {'refused': [18]}, {}),
    ('feito 19 20 21 às 14h30', {'done': [19, 20, 21]}, {}),
    ('menino de 3 anos com diarreia na 22', {}, {'sick': [22]}),
    ('DOENTE 24, bebé de 8 meses, fezes líquidas', {'sick': [24]}, {}),
    ('feito 28 a 31', {'done': [28, 29, 30, 31]}, {}),
    ('restam 7 kits. feito 44', {'done': [44]}, {}),
    ("5 et 6 c'est fait", {'done': [5, 6]}, {}),
    ('fini la 7, la 8 personne', {'done': [7], 'locked': [8]}, {}),
    ('fait 9 10 11, 12 fermé', {'done': [9, 10, 11], 'locked': [12]}, {}),
    ('malade au 13, vieux monsieur, il vomit depuis hier', {'sick': [13]}, {}),
    ("14 refuse d'ouvrir", {'refused': [14]}, {}),
    ('fait 15 à 18', {'done': [15, 16, 17, 18]}, {}),
    ('visité 20 à 16h', {'done': [20]}, {}),
    ('la fille du 21 a la diarrhée, 6 ans', {}, {'sick': [21]}),
    ('fermé 22 et 23, je repasse demain 8h', {'locked': [22, 23]}, {}),
    ('MALADE 24 et 26, deux cas de diarrhée', {'sick': [24, 26]}, {}),
    ('il reste 9 kits, fait 27 28', {'done': [27, 28]}, {}),
    ('annuler 27', {'undo': [27]}, {}),
    ('ya hice la 5 y la 6', {'done': [5, 6]}, {}),
    ('listo 7 8 9, la 10 cerrada', {'done': [7, 8, 9], 'locked': [10]}, {}),
    ('en la 11 no hay nadie', {'locked': [11]}, {}),
    ('hecho 12 a las 3 de la tarde', {'done': [12]}, {}),
    ('señora enferma en la 13 con vómitos', {'sick': [13]}, {}),
    ('rechazaron en la 14', {'refused': [14]}, {}),
    ('visitada 15, visitada 16, todos sanos', {'done': [15, 16]}, {}),
    ('niña 4 años con diarrea en casa 17', {}, {'sick': [17]}),
    ('hechas de la 18 a la 21', {'done': [18, 19, 20, 21]}, {}),
    ('no terminé la 22', {}, {}),
    ('ENFERMO 23 hombre 50 años no para de vomitar', {'sick': [23]}, {}),
    ('quedan 6 kits, hecho 24', {'done': [24]}, {}),
    ('cerrado 26 27 vuelvo el 28', {'locked': [26, 27]}, {}),
    ('nimemaliza 5 na 6', {'done': [5, 6]}, {}),
    ('nyumba 7 na 8 zimekamilika', {'done': [7, 8]}, {}),
    ('9 imefungwa, 10 imefungwa', {'locked': [9, 10]}, {}),
    ('mgonjwa nyumba 11, mama anatapika sana', {'sick': [11]}, {}),
    ('tayari 12 13 14 saa 4', {'done': [12, 13, 14]}, {}),
    ('mtoto wa miaka 3 anaharisha nyumba 16', {}, {'sick': [16]}),
    ('amekataa 17', {'refused': [17]}, {}),
    ('hakuna mtu 18', {'locked': [18]}, {}),
    ('bado sijaenda 19', {}, {}),
    ('kamili 20 hadi 23', {'done': [20, 21, 22, 23]}, {}),
    ('vifaa vimebaki 8, kamili 24', {'done': [24]}, {}),
    ('mzee nyumba 26 anaumwa tumbo na kuharisha', {}, {'sick': [26]}),
]  # fmt: skip
ASKED = [
    ('went to 20 twice, nobody answers', [20]),
    ('d0ne 14', [14]),
    ('doen 18 19', [18, 19]),
    ('tudo bem na 23, ninguém doente, feito', [23]),
    ('ainda não fiz a 26, só a 27', [27]),
    ('pas de malade au 19, fait', [19]),
    ('hakuna mgonjwa 15, kamili', [15]),
]  # fmt: skip


@pytest.mark.parametrize(("text", "doors", "may"), TESTER_2)
def test_the_testers_second_list(text, doors, may):
    got = fieldtext.parse(text)["actions"]
    got = {k: sorted(v) for k, v in got.items()}
    assert got in (doors, {**doors, **may})


@pytest.mark.parametrize(("text", "numbers"), ASKED)
def test_a_text_that_is_not_understood_is_asked_about(text, numbers):
    p = fieldtext.parse(text)
    assert p["actions"] == {} and set(numbers) <= set(p["unsure"])


@pytest.mark.parametrize(
    ("text", "doors", "named"),
    [
        ("fait 5 6, le 12", {"done": [5, 6]}, [12]),  # the 12th, a date
        ("hecho 2 a las 10 y 4", {"done": [2]}, [4]),  # at ten past, not doors 2 to 10
        ("done 14 with 2", {"done": [14]}, [2]),
        ("kamili 4, 5 bado", {"done": [4]}, [5]),
        ("done 4 5 not yet", {"done": [4]}, [5]),
        ("fait 4, 5 pas encore", {"done": [4]}, [5]),
        ("done 5 6 nobody sick", {"done": [5, 6]}, []),
        ("11 locked 9 ok", {"locked": [11], "done": [9]}, []),
        ("boy 14 ok", {}, []),  # his age
        ("is 14 ok?", {}, [14]),
        ("DONE 9 UNDO", {}, [9]),
        ("DONE 9, SICK 10, UNDO", {"done": [9], "sick": [10]}, []),
        ("fait 14, 8 personne", {"done": [14]}, [8]),
        ("I did not go to 15. DONE 15", {"done": [15]}, []),
    ],
)  # fmt: skip
def test_a_door_nobody_visited_is_never_marked(text, doors, named):
    p = fieldtext.parse(text)
    assert (p["actions"], p["unsure"]) == (doors, named)


# The tester's third list (round 5), mostly traps: times, counts, questions, corrections. 56 of 72 were fully right.
# A door it expects and the reader does not understand may stay unmarked, but then the reply names it.
TESTER_3 = [
    ('DONE 5 6 at 7 pm', {'done': [5, 6]}, {}),
    ('did 8 and 9, will do 10 tomorrow', {'done': [8, 9]}, {}),
    ('tomorrow 11 and 12', {}, {}),
    ('did you mean 13 or 14?', {}, {}),
    ('should we go to 15?', {}, {}),
    ('done 16 but 17 not yet', {'done': [16]}, {}),
    ('all done except 18 and 19', {}, {}),
    ('done 20 to 25 except 22 and 23', {'done': [20, 21, 24, 25]}, {}),
    ('DONE 26, except the baby aged 12', {'done': [26]}, {}),
    ('27 done, 28 ok but 29 locked', {'done': [27, 28], 'locked': [29]}, {}),
    ('30 not ok, child vomiting', {}, {'sick': [30]}),
    ('man 31 years, not sick, DONE 32', {'done': [32]}, {}),
    ('is 33 done?', {}, {}),
    ('have not done 34 35', {}, {}),
    ('DONE 36 on 27/12', {'done': [36]}, {}),
    ('still 8 doors to go, done 37', {'done': [37]}, {}),
    ('meeting at 9 ok', {}, {}),
    ('will be back at 10 ok?', {}, {}),
    ('kits 12 ok', {}, {}),
    ('DONE 38 39 wait no 39 is locked', {'done': [38], 'locked': [39]}, {}),
    ('DONE 40 to 44 not 42', {'done': [40, 41, 43, 44]}, {}),
    ('Done 45. Tomorrow 46 47 48.', {'done': [45]}, {}),
    ('done with 13 of 20 houses', {}, {}),
    ('team of 14 ok, done 49', {'done': [49]}, {}),
    ('10 to 14 are for team C', {}, {}),
    ('DONE 50 and 51 but come back to 52 at 13', {'done': [50, 51]}, {}),
    ('SICK 41, aged 42', {'sick': [41]}, {}),
    ('feito 5 a 9 menos a 7', {'done': [5, 6, 8, 9]}, {}),
    ('amanhã faço 10 e 11', {}, {}),
    ('já posso ir à 12?', {}, {}),
    ('feito 13, falta 14 e 15', {'done': [13]}, {}),
    ('às 16 ok', {}, {}),
    ('fiz a 17 e a 18 às 19h', {'done': [17, 18]}, {}),
    ('todas menos 20 e 21', {}, {}),
    ('bebé de 22 meses está bem, feito 23', {'done': [23]}, {}),
    ('não feito 24 25', {}, {}),
    ('feito 26, a 27 ainda não', {'done': [26]}, {}),
    ('volto no dia 28, ok', {}, {}),
    ('doente na 29, homem de 30 anos', {'sick': [29]}, {}),
    ('fait 5 à 9 sauf 7', {'done': [5, 6, 8, 9]}, {}),
    ('demain je fais 10 et 11', {}, {}),
    ('rdv à 12h ok', {}, {}),
    ('est-ce que 13 est fait ?', {}, {}),
    ('fait 14 et 15, pas 16', {'done': [14, 15]}, {}),
    ('fait 17, reste 18 19 20', {'done': [17]}, {}),
    ('enfant de 21 mois va bien, fait 22', {'done': [22]}, {}),
    ('pas encore fait 23', {}, {}),
    ('fini à 16h30, 24 et 25 ok', {'done': [24, 25]}, {}),
    ('tout est fait sauf 26', {}, {}),
    ('malade au 27, femme de 28 ans', {'sick': [27]}, {}),
    ('hecho 5 al 9 menos 7', {'done': [5, 6, 8, 9]}, {}),
    ('mañana hago la 10 y la 11', {}, {}),
    ('¿ya está hecha la 12?', {}, {}),
    ('hecho 13, falta la 14', {'done': [13]}, {}),
    ('la 15 y la 16 listas, la 17 no', {'done': [15, 16]}, {}),
    ('a las 18 ok', {}, {}),
    ('hice la 19 pero no la 20', {'done': [19]}, {}),
    ('todavía no hice la 21 ni la 22', {}, {}),
    ('llego a las 10, listo 23', {'done': [23]}, {}),
    ('tengo 24 kits, todo ok', {}, {}),
    ('enferma en la 25, mujer de 26 años, y la 27 hecha', {'sick': [25], 'done': [27]}, {}),
    ('nimemaliza 5 hadi 9 isipokuwa 7', {'done': [5, 6, 8, 9]}, {}),
    ('kesho nitaenda 10 na 11', {}, {}),
    ('je, 12 imekamilika?', {}, {}),
    ('tayari 13, bado 14 na 15', {'done': [13]}, {}),
    ('saa 16 sawa', {}, {}),
    ('nimefika 17 lakini hakuna mtu', {'locked': [17]}, {}),
    ('sijamaliza 18 19', {}, {}),
    ('mtoto wa miezi 20 ni mzima, tayari 21', {'done': [21]}, {}),
    ('nyumba 22 sawa, 23 sawa, 24 imefungwa', {'done': [22, 23], 'locked': [24]}, {}),
    ('kamili 25 na 26 saa 10', {'done': [25, 26]}, {}),
    ('mgonjwa 27, mwanamke miaka 28', {'sick': [27]}, {}),
]  # fmt: skip


@pytest.mark.parametrize(("text", "doors", "may"), TESTER_3)
def test_the_testers_traps(text, doors, may):
    p = fieldtext.parse(text)
    got = {(k, n) for k, v in p["actions"].items() for n in v}
    want = {(k, n) for k, v in doors.items() for n in v}
    assert got <= want | {(k, n) for k, v in may.items() for n in v}  # never a door nobody visited
    assert {n for _, n in want - got} <= set(p["unsure"])  # never a door dropped in silence


@pytest.mark.parametrize(
    ("text", "doors"),
    [
        ("DONE 14 is locked", {}), ("DONE 14 15 is locked", {"done": [14]}), ("10 ok", {}), ("house 9 ok", {"done": [9]}),
        ("24 and 25 ok", {"done": [24, 25]}), ("done 5. is 6 locked? sick 7?", {"done": [5], "sick": [7]}),
        ("feito 13 de 20", {}), ("at 14 nobody home", {"locked": [14]}), ("child at 14 sick", {"sick": [14]}),
        ("can I go home, DONE 14", {"done": [14]}), ("done 5 6, is 7 on my list", {"done": [5, 6]}),
    ],
)  # fmt: skip
def test_ok_questions_and_corrections(text, doors):
    assert fieldtext.parse(text)["actions"] == doors


@pytest.mark.parametrize(
    ("text", "doors", "named"),
    [
        ("14 done at 9", {"done": [14]}, [9]), ("14 15 done at 9", {"done": [14, 15]}, [9]),
        ("14 done at 9, 15 locked", {"done": [14], "locked": [15]}, [9]), ("14 locked back at 16", {"locked": [14]}, [16]),
        ("14 done 15", {}, [14, 15]), ("14 done 3 boys", {"done": [14]}, []), ("14 done 15 done 16", {"done": [14, 15]}, [16]),
        ("9 done 10 ok", {"done": [9, 10]}, []), ("team 3 done 14 15", {"done": [14, 15]}, [3]),
        ("boss 14 done at 9", {}, [14, 9]), ("14 sick 15", {"sick": [14]}, [15]), ("DONE 14, 15 LOCKED 16", {"done": [14, 15], "locked": [16]}, []),
        ("11 locked at 9 ok", {"locked": [11]}, [9]),
        ("done 14 or 15", {}, [14, 15]), ("done 14 now 15", {"done": [14]}, [15]), ("cannot get 14 done", {}, [14]),
        ("done today 14 15", {"done": [14, 15]}, []), ("14 will be done tomorrow", {}, [14]), ("please mark 14 as done", {}, [14]),
    ],
)  # fmt: skip
def test_numbers_on_both_sides_of_the_word(text, doors, named):
    p = fieldtext.parse(text)
    assert (p["actions"], p["unsure"]) == (doors, named)
