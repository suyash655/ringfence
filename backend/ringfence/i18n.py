"""Outbound message text in the district's language.

Five languages: English, Portuguese, French, Spanish, Swahili. The translations are RingFence's
own and have NOT been reviewed by native speakers (the console says so). Command words that
people type back (APPROVE, PLAN, STATUS ...) stay the same in every language; reply keywords for
teams have local words too (see visits.KEYWORDS).

Use: t(lang, "case_located", label="C3"). A missing language or key falls back to English.
"""

from __future__ import annotations

import sqlite3

SUPPORTED = ("en", "pt", "fr", "es", "sw")
LANG_NAMES = {"en": "English", "pt": "Portuguese", "fr": "French", "es": "Spanish", "sw": "Swahili"}
REVIEW_NOTE = "Translations are RingFence's own, not reviewed by native speakers."

M: dict[str, dict[str, str]] = {
    "held": {
        "en": "Received and saved. RingFence is paused by the district officer; your report is read as soon as it is switched back on.",
        "pt": "Recebido e guardado. O RingFence está em pausa por ordem do responsável distrital; o seu relato será lido assim que for retomado.",
        "fr": "Reçu et enregistré. RingFence est mis en pause par le responsable du district ; votre message sera lu dès la reprise.",
        "es": "Recibido y guardado. El responsable del distrito ha pausado RingFence; su mensaje se leerá en cuanto se reanude.",
        "sw": "Imepokelewa na kuhifadhiwa. Afisa wa wilaya amesimamisha RingFence kwa muda; ripoti yako itasomwa mara itakaporejeshwa.",
    },
    "not_a_case": {
        "en": "Thanks. This does not look like a report of acute watery diarrhoea, so no case was opened. "
        "If someone has watery diarrhoea, send the age and the exact home location.",
        "pt": "Obrigado. Isto não parece um relato de diarreia aguda aquosa, por isso não foi aberto nenhum caso. "
        "Se alguém tiver diarreia aquosa, envie a idade e a localização exata da casa.",
        "fr": "Merci. Ce message ne semble pas signaler une diarrhée aqueuse aiguë : aucun cas n'a été ouvert. "
        "Si quelqu'un a une diarrhée aqueuse, envoyez son âge et l'emplacement exact du domicile.",
        "es": "Gracias. Esto no parece un reporte de diarrea acuosa aguda, así que no se abrió ningún caso. "
        "Si alguien tiene diarrea acuosa, envíe la edad y la ubicación exacta de la casa.",
        "sw": "Asante. Ujumbe huu hauonekani kuwa taarifa ya kuhara kwa maji, kwa hiyo hakuna kesi iliyofunguliwa. "
        "Ikiwa mtu anaharisha maji, tuma umri wake na mahali halisi pa nyumba.",
    },
    "case_located": {
        "en": "Case {label} logged and located. The district officer will review the response ring.",
        "pt": "Caso {label} registado e localizado. O responsável distrital vai rever o anel de resposta.",
        "fr": "Cas {label} enregistré et localisé. Le responsable du district va examiner l'anneau d'intervention.",
        "es": "Caso {label} registrado y ubicado. El responsable del distrito revisará el anillo de respuesta.",
        "sw": "Kesi {label} imesajiliwa na mahali pake pamejulikana. Afisa wa wilaya atakagua mzunguko wa hatua.",
    },
    "case_needs_pin": {
        "en": "Case {label} logged. We need the exact home: please share a location pin, or describe the house "
        "(street and number, or the nearest landmark and which side). The officer can also place the pin on the map.",
        "pt": "Caso {label} registado. Precisamos da casa exata: partilhe a localização (pin) ou descreva a casa "
        "(rua e número, ou o ponto de referência mais próximo e de que lado). O responsável também pode marcar o pin no mapa.",
        "fr": "Cas {label} enregistré. Il nous faut le domicile exact : partagez une localisation, ou décrivez la maison "
        "(rue et numéro, ou le repère le plus proche et de quel côté). Le responsable peut aussi placer le point sur la carte.",
        "es": "Caso {label} registrado. Necesitamos la casa exacta: comparta una ubicación, o describa la casa "
        "(calle y número, o el punto de referencia más cercano y de qué lado). El responsable también puede marcar el punto en el mapa.",
        "sw": "Kesi {label} imesajiliwa. Tunahitaji nyumba halisi: tafadhali tuma eneo (location pin), au eleza nyumba "
        "(mtaa na namba, au alama ya karibu na upande gani). Afisa pia anaweza kuweka alama kwenye ramani.",
    },
    "status": {
        "en": "Day {day}: {rings} rings, coverage {cov}% of {hh} est. households, {kits} kits left, {pins} cases need a pin.",
        "pt": "Dia {day}: {rings} anéis, cobertura {cov}% de {hh} agregados (estimativa), {kits} kits restantes, {pins} casos precisam de pin.",
        "fr": "Jour {day} : {rings} anneaux, couverture {cov} % de {hh} ménages (estimation), {kits} kits restants, {pins} cas à placer sur la carte.",
        "es": "Día {day}: {rings} anillos, cobertura {cov}% de {hh} hogares (estimación), {kits} kits restantes, {pins} casos sin ubicar en el mapa.",
        "sw": "Siku {day}: mizunguko {rings}, imefikia {cov}% ya kaya {hh} (makadirio), vifaa {kits} vimebaki, kesi {pins} zinahitaji alama ya ramani.",
    },
    "help": {
        "en": "Commands: PLAN, NEXT DAY, STATUS, or APPROVE <code>.",
        "pt": "Comandos: PLAN, NEXT DAY, STATUS ou APPROVE <código>.",
        "fr": "Commandes : PLAN, NEXT DAY, STATUS ou APPROVE <code>.",
        "es": "Comandos: PLAN, NEXT DAY, STATUS o APPROVE <código>.",
        "sw": "Amri: PLAN, NEXT DAY, STATUS, au APPROVE <namba>.",
    },
    "card_head": {
        "en": "APPROVAL NEEDED · plan {d}",
        "pt": "APROVAÇÃO NECESSÁRIA · plano {d}",
        "fr": "APPROBATION REQUISE · plan {d}",
        "es": "SE NECESITA APROBACIÓN · plan {d}",
        "sw": "IDHINI INAHITAJIKA · mpango {d}",
    },
    "card_counts": {
        "en": "{n} team-days · {hh} households (est.) · {kits} kits",
        "pt": "{n} dias-equipa · {hh} agregados (estim.) · {kits} kits",
        "fr": "{n} jours-équipe · {hh} ménages (estim.) · {kits} kits",
        "es": "{n} días-equipo · {hh} hogares (estim.) · {kits} kits",
        "sw": "siku-za-timu {n} · kaya {hh} (makadirio) · vifaa {kits}",
    },
    "card_reply": {
        "en": "Reply: APPROVE {code}\nFingerprint {fp}…",
        "pt": "Responda: APPROVE {code}\nImpressão digital {fp}…",
        "fr": "Répondez : APPROVE {code}\nEmpreinte {fp}…",
        "es": "Responda: APPROVE {code}\nHuella {fp}…",
        "sw": "Jibu: APPROVE {code}\nAlama ya utambulisho {fp}…",
    },
    "no_match": {
        "en": "No draft plan matches that code. Nothing was approved.",
        "pt": "Nenhum plano em rascunho corresponde a esse código. Nada foi aprovado.",
        "fr": "Aucun projet de plan ne correspond à ce code. Rien n'a été approuvé.",
        "es": "Ningún plan en borrador coincide con ese código. No se aprobó nada.",
        "sw": "Hakuna rasimu ya mpango inayolingana na namba hiyo. Hakuna kilichoidhinishwa.",
    },
    "not_approved": {
        "en": "Not approved: {reason}",
        "pt": "Não aprovado: {reason}",
        "fr": "Non approuvé : {reason}",
        "es": "No aprobado: {reason}",
        "sw": "Haijaidhinishwa: {reason}",
    },
    "approved": {
        "en": "Approved plan {d} ({strength} approval). Dispatch will re-check the fingerprint.",
        "pt": "Plano {d} aprovado (aprovação {strength}). O envio vai verificar de novo a impressão digital.",
        "fr": "Plan {d} approuvé (approbation {strength}). L'envoi revérifiera l'empreinte.",
        "es": "Plan {d} aprobado (aprobación {strength}). El envío volverá a verificar la huella.",
        "sw": "Mpango {d} umeidhinishwa (idhini {strength}). Utumaji utakagua tena alama ya utambulisho.",
    },
    "visit_updated": {
        "en": "{n} buildings updated",
        "pt": "{n} edifícios atualizados",
        "fr": "{n} bâtiments mis à jour",
        "es": "{n} edificios actualizados",
        "sw": "majengo {n} yamesasishwa",
    },
    "visit_updated_one": {
        "en": "{n} building updated",
        "pt": "{n} edifício atualizado",
        "fr": "{n} bâtiment mis à jour",
        "es": "{n} edificio actualizado",
        "sw": "jengo {n} limesasishwa",
    },
    "numbers_not_used": {
        "en": "Numbers NOT used, please check: {ids}. Write one word and its buildings, e.g. DONE 14 15",
        "pt": "Números NÃO usados, verifique: {ids}. Escreva uma palavra e os seus edifícios, ex.: FEITO 14 15",
        "fr": "Numéros NON utilisés, à vérifier : {ids}. Écrivez un mot et ses bâtiments, ex. : FAIT 14 15",
        "es": "Números NO usados, revise: {ids}. Escriba una palabra y sus edificios, ej.: HECHO 14 15",
        "sw": "Namba HAZIJATUMIKA, tafadhali angalia: {ids}. Andika neno moja na majengo yake, mfano KAMILI 14 15",
    },
    "sick_again": {
        "en": "SICK noted again: the same case is active there",
        "pt": "DOENTE registado de novo: o mesmo caso está ativo nesse local",
        "fr": "MALADE noté à nouveau : le même cas est actif à cet endroit",
        "es": "ENFERMO anotado de nuevo: el mismo caso sigue activo allí",
        "sw": "MGONJWA imeandikwa tena: kesi ile ile iko hai hapo",
    },
    "sick_undone": {
        "en": "SICK taken back at {ids}. The case stays open until the district officer closes it",
        "pt": "DOENTE anulado em {ids}. O caso fica aberto até o responsável distrital o fechar",
        "fr": "MALADE annulé au {ids}. Le cas reste ouvert jusqu'à ce que le responsable du district le ferme",
        "es": "ENFERMO anulado en {ids}. El caso sigue abierto hasta que el responsable del distrito lo cierre",
        "sw": "MGONJWA imetenguliwa kwenye {ids}. Kesi inabaki wazi hadi afisa wa wilaya aifunge",
    },
    "visit_format": {
        "en": "Write what happened and the building number, e.g. DONE 14 15, LOCKED 16, SICK 17. "
        "To report a sick person, write the symptoms, the age and the place",
        "pt": "Escreva o que aconteceu e o número do edifício, ex.: FEITO 14 15, FECHADO 16, DOENTE 17. "
        "Para comunicar uma pessoa doente, escreva os sintomas, a idade e o local",
        "fr": "Écrivez ce qui s'est passé et le numéro du bâtiment, ex. : FAIT 14 15, FERMÉ 16, MALADE 17. "
        "Pour signaler un malade, écrivez les symptômes, l'âge et le lieu",
        "es": "Escriba qué pasó y el número del edificio, ej.: HECHO 14 15, CERRADO 16, ENFERMO 17. "
        "Para avisar de una persona enferma, escriba los síntomas, la edad y el lugar",
        "sw": "Andika kilichotokea na namba ya jengo, mf.: KAMILI 14 15, IMEFUNGWA 16, MGONJWA 17. "
        "Kuripoti mgonjwa, andika dalili, umri na mahali",
    },
    "visit_not_in_list": {
        "en": "{n} not in your list: {ids}",
        "pt": "{n} fora da sua lista: {ids}",
        "fr": "{n} hors de votre liste : {ids}",
        "es": "{n} fuera de su lista: {ids}",
        "sw": "{n} hayako kwenye orodha yako: {ids}",
    },
    "sick_where": {
        "en": "SICK {ids} noted: a case was opened, but this door is not on your list. Tell the officer where it is",
        "pt": "DOENTE {ids} registado: foi aberto um caso, mas esta porta não está na sua lista. Diga ao responsável onde fica",
        "fr": "MALADE {ids} noté : un cas a été ouvert, mais cette porte n'est pas sur votre liste. Dites au responsable où elle est",
        "es": "ENFERMO {ids} anotado: se abrió un caso, pero esta puerta no está en su lista. Diga al responsable dónde está",
        "sw": "MGONJWA {ids} imepokelewa: kesi imefunguliwa, lakini mlango huu haupo kwenye orodha yako. Mwambie afisa ulipo",
    },
    "visit_sick": {
        "en": "SICK noted: a new case was logged there and the officer was asked to ring it and re-plan",
        "pt": "DOENTE registado: foi aberto um novo caso nesse local e o responsável foi avisado para criar o anel e replanear",
        "fr": "MALADE noté : un nouveau cas a été enregistré à cet endroit et le responsable doit tracer l'anneau et replanifier",
        "es": "ENFERMO anotado: se registró un caso nuevo allí y se pidió al responsable crear el anillo y replanificar",
        "sw": "MGONJWA amebainishwa: kesi mpya imesajiliwa hapo na afisa ameombwa kuweka mzunguko na kupanga upya",
    },
    # Nearest treatment point after a SICK report. The danger signs are the WHO signs of severe
    # dehydration (lethargic/unconscious, sunken eyes, not able to drink, skin pinch goes back very
    # slowly). Wording and translations: verify with the national SOP and native speakers.
    "sick_refer": {
        "en": "Nearest treatment point: {name}, about {km} km away in a straight line ({source}). Take the sick person there now and give ORS (oral rehydration solution) on the way. Go urgently if very sleepy or hard to wake, unable to drink, eyes sunken, or a skin pinch goes back very slowly (WHO signs of severe dehydration). Advice text not yet reviewed by a clinician.",
        "pt": "Posto de tratamento mais próximo: {name}, a cerca de {km} km em linha reta ({source}). Leve o doente para lá agora e dê SRO (soro de reidratação oral) no caminho. Urgente se estiver muito sonolento ou difícil de acordar, não conseguir beber, tiver os olhos encovados, ou se a prega da pele voltar muito devagar (sinais de desidratação grave da OMS). Texto ainda não revisto por um clínico.",
        "fr": "Point de traitement le plus proche : {name}, à environ {km} km à vol d'oiseau ({source}). Emmenez le malade là-bas maintenant et donnez des SRO (sels de réhydratation orale) en chemin. Urgent s'il est très somnolent ou difficile à réveiller, incapable de boire, a les yeux enfoncés, ou si le pli cutané s'efface très lentement (signes de déshydratation sévère de l'OMS). Texte pas encore relu par un clinicien.",
        "es": "Punto de tratamiento más cercano: {name}, a unos {km} km en línea recta ({source}). Lleve al enfermo allí ahora y dele SRO (sales de rehidratación oral) por el camino. Urgente si está muy somnoliento o cuesta despertarlo, no puede beber, tiene los ojos hundidos o el pliegue de la piel vuelve muy despacio (signos de deshidratación grave de la OMS). Texto aún no revisado por un clínico.",
        "sw": "Kituo cha matibabu kilicho karibu: {name}, takriban km {km} kwa mstari ulionyooka ({source}). Mpeleke mgonjwa huko sasa na umpe ORS (chumvi ya kurejesha maji mwilini) njiani. Haraka ikiwa ana usingizi mzito au ni vigumu kumwamsha, hawezi kunywa, macho yamezama, au ngozi ikibanwa inarudi polepole sana (dalili za WHO za upungufu mkubwa wa maji mwilini). Maandishi haya bado hayajakaguliwa na daktari.",
    },
    "sick_no_point": {
        "en": "No treatment point is on file for this district: call the officer now and give ORS while you wait",
        "pt": "Não há posto de tratamento registado neste distrito: ligue já ao responsável e dê SRO enquanto espera",
        "fr": "Aucun point de traitement enregistré pour ce district : appelez le responsable maintenant et donnez des SRO en attendant",
        "es": "No hay punto de tratamiento registrado en este distrito: llame ya al responsable y dé SRO mientras espera",
        "sw": "Hakuna kituo cha matibabu kilichosajiliwa wilayani: mpigie afisa sasa na umpe ORS mkisubiri",
    },
    "tp_officer": {
        "en": "set by the district officer",
        "pt": "indicado pelo responsável distrital",
        "fr": "indiqué par le responsable de district",
        "es": "indicado por el responsable del distrito",
        "sw": "imewekwa na afisa wa wilaya",
    },
    "visit_help": {
        "en": "HELP received: the officer has been alerted",
        "pt": "AJUDA recebida: o responsável foi alertado",
        "fr": "AIDE reçue : le responsable a été alerté",
        "es": "AYUDA recibida: se avisó al responsable",
        "sw": "MSAADA umepokelewa: afisa amearifiwa",
    },
    "dispatch": {
        "en": "{team} · Day {day} · Ring {ring}\nBuildings (nearest first): {ids}\n"
        "Reply e.g.: DONE 14 15, 16 LOCKED · SICK 17 · STOCK 12 · HELP\nPlan {d}",
        "pt": "{team} · Dia {day} · Anel {ring}\nEdifícios (mais próximos primeiro): {ids}\n"
        "Responda p. ex.: FEITO 14 15, 16 FECHADO · DOENTE 17 · STOCK 12 · AJUDA\nPlano {d}",
        "fr": "{team} · Jour {day} · Anneau {ring}\nBâtiments (les plus proches d'abord) : {ids}\n"
        "Répondez p. ex. : FAIT 14 15, 16 FERME · MALADE 17 · STOCK 12 · AIDE\nPlan {d}",
        "es": "{team} · Día {day} · Anillo {ring}\nEdificios (los más cercanos primero): {ids}\n"
        "Responda p. ej.: HECHO 14 15, 16 CERRADO · ENFERMO 17 · STOCK 12 · AYUDA\nPlan {d}",
        "sw": "{team} · Siku {day} · Mzunguko {ring}\nMajengo (ya karibu kwanza): {ids}\n"
        "Jibu mfano: KAMILI 14 15, 16 IMEFUNGWA · MGONJWA 17 · STOCK 12 · MSAADA\nMpango {d}",
    },
    "reminder": {
        "en": "Reminder (day {day}): {n} buildings from your list are still open: {ids}. Reply DONE/LOCKED/REFUSED/SICK + numbers.",
        "pt": "Lembrete (dia {day}): {n} edifícios da sua lista ainda estão em aberto: {ids}. Responda FEITO/FECHADO/RECUSOU/DOENTE + números.",
        "fr": "Rappel (jour {day}) : {n} bâtiments de votre liste restent à visiter : {ids}. Répondez FAIT/FERME/REFUSE/MALADE + numéros.",
        "es": "Recordatorio (día {day}): {n} edificios de su lista siguen pendientes: {ids}. Responda HECHO/CERRADO/RECHAZO/ENFERMO + números.",
        "sw": "Kikumbusho (siku {day}): majengo {n} kwenye orodha yako bado hayajatembelewa: {ids}. Jibu KAMILI/IMEFUNGWA/AMEKATAA/MGONJWA + namba.",
    },
    "card_check": {
        "en": "Checker: {ok} · Simulator (made-up model, not a forecast): {a} cases vs {b} with an equal team split",
        "pt": "Verificador: {ok} · Pontuação do modelo simplificado (SIMULADA, não é previsão): {a} vs SOP {b}",
        "fr": "Vérificateur : {ok} · Score du modèle simplifié (SIMULÉ, pas une prévision) : {a} contre SOP {b}",
        "es": "Verificador: {ok} · Puntuación del modelo simplificado (SIMULADA, no es pronóstico): {a} vs SOP {b}",
        "sw": "Kikaguzi: {ok} · Alama ya modeli rahisi (WA KUBUNI, si utabiri): {a} dhidi ya SOP {b}",
    },
    "rules": {"en": "Rules: {rules}", "pt": "Regras: {rules}", "fr": "Règles : {rules}", "es": "Reglas: {rules}", "sw": "Kanuni: {rules}"},
    "rule_index": {
        "en": "case home day 1", "pt": "casa do caso no dia 1", "fr": "maison du cas le jour 1",
        "es": "casa del caso el día 1", "sw": "nyumba ya kesi siku ya 1",
    },
    "rule_no_index": {
        "en": "case home: no rule", "pt": "casa do caso: sem regra", "fr": "maison du cas : pas de règle",
        "es": "casa del caso: sin regla", "sw": "nyumba ya kesi: hakuna kanuni",
    },
    "rule_day2": {
        "en": "{p} of households by day 2", "pt": "{p} dos agregados até ao dia 2", "fr": "{p} des ménages avant le jour 2",
        "es": "{p} de los hogares para el día 2", "sw": "{p} ya kaya kufikia siku ya 2",
    },
    "rule_day3": {"en": "{p} by day 3", "pt": "{p} até ao dia 3", "fr": "{p} avant le jour 3", "es": "{p} para el día 3", "sw": "{p} kufikia siku ya 3"},
    "relaxed": {
        "en": "RELAXED by agent proposal (you are approving this): {text}",
        "pt": "REGRA ALIVIADA por proposta do agente (está a aprovar isto): {text}",
        "fr": "RÈGLE ASSOUPLIE sur proposition de l'agent (vous approuvez ceci) : {text}",
        "es": "REGLA RELAJADA por propuesta del agente (usted aprueba esto): {text}",
        "sw": "KANUNI IMELEGEZWA kwa pendekezo la wakala (unaidhinisha hili): {text}",
    },
    "team_name": {"en": "Team {x}", "pt": "Equipa {x}", "fr": "Équipe {x}", "es": "Equipo {x}", "sw": "Timu {x}"},
    "case_duplicate": {
        "en": "Case {label} logged. It may be the same person as case {first} (same house, last 48 h), so the officer will check before sending teams again.",
        "pt": "Caso {label} registado. Pode ser a mesma pessoa do caso {first} (mesma casa, últimas 48 h); o responsável vai verificar antes de enviar equipas de novo.",
        "fr": "Cas {label} enregistré. Il s'agit peut-être de la même personne que le cas {first} (même maison, dernières 48 h) : le responsable vérifiera avant de renvoyer des équipes.",
        "es": "Caso {label} registrado. Puede ser la misma persona que el caso {first} (misma casa, últimas 48 h); el responsable lo comprobará antes de enviar equipos otra vez.",
        "sw": "Kesi {label} imesajiliwa. Huenda ni mtu yule yule wa kesi {first} (nyumba ile ile, saa 48 zilizopita); afisa atakagua kabla ya kutuma timu tena.",
    },
    # Telegram bot (public reporters and linked staff)
    "tg_notice": {
        "en": "RingFence (DEMO, {district}) — cholera case reports.\nPrivacy: we keep the text you send, the place you describe and this chat's id (to reply). We do not keep your phone number. Please do not write anyone's name. With AI switched on, the text is read by Google Gemini and places are looked up on OpenStreetMap. Reports are kept until the demo is reset. Reports go to the district health officer. Send /stop at any time to stop messages.\nTo report, send ONE message: what you see, the person's age, and the exact place (house, street, landmark). Sending a report means you agree to this.\nThis is not a diagnosis. If someone has severe diarrhoea or cannot drink, go to the nearest health facility now.",
        "pt": "RingFence (DEMO, {district}) — relatos de casos de cólera.\nPrivacidade: guardamos o texto que envia, o local que descreve e o id deste chat (para responder). Não guardamos o seu número. Por favor não escreva o nome de ninguém. Com a IA ligada, o texto é lido pelo Google Gemini e os locais são procurados no OpenStreetMap. Os relatos ficam guardados até a demonstração ser reiniciada. Os relatos vão para o responsável distrital de saúde. Envie /stop a qualquer momento para parar as mensagens.\nPara relatar, envie UMA mensagem: o que vê, a idade da pessoa e o local exato (casa, rua, ponto de referência). Ao enviar um relato, concorda com isto.\nIsto não é um diagnóstico. Se alguém tiver diarreia grave ou não conseguir beber, vá já à unidade de saúde mais próxima.",
        "fr": "RingFence (DÉMO, {district}) — signalement de cas de choléra.\nConfidentialité : nous gardons le texte envoyé, le lieu décrit et l'identifiant de ce chat (pour répondre), pas votre numéro. N'écrivez le nom de personne. Avec l'IA activée, le texte est lu par Google Gemini et les lieux sont cherchés sur OpenStreetMap. Les signalements sont gardés jusqu'à la remise à zéro de la démo. Les signalements vont au responsable de santé du district. Envoyez /stop à tout moment pour arrêter les messages.\nPour signaler, envoyez UN message : ce que vous voyez, l'âge de la personne et le lieu exact (maison, rue, repère). Envoyer un signalement vaut accord.\nCeci n'est pas un diagnostic. Si une personne a une diarrhée grave ou ne peut pas boire, allez tout de suite au centre de santé le plus proche.",
        "es": "RingFence (DEMO, {district}) — reportes de casos de cólera.\nPrivacidad: guardamos el texto que envía, el lugar que describe y el id de este chat (para responder), no su número. Por favor no escriba el nombre de nadie. Con la IA activada, el texto lo lee Google Gemini y los lugares se buscan en OpenStreetMap. Los reportes se guardan hasta que se reinicie la demo. Los reportes van al responsable de salud del distrito. Envíe /stop en cualquier momento para dejar de recibir mensajes.\nPara reportar, envíe UN mensaje: lo que ve, la edad de la persona y el lugar exacto (casa, calle, punto de referencia). Al enviar un reporte acepta esto.\nEsto no es un diagnóstico. Si alguien tiene diarrea grave o no puede beber, vaya ya al centro de salud más cercano.",
        "sw": "RingFence (MAJARIBIO, {district}) — taarifa za kesi za kipindupindu.\nFaragha: tunahifadhi maandishi unayotuma, mahali unapoeleza na kitambulisho cha mazungumzo haya (ili kujibu), si namba yako. Tafadhali usiandike jina la mtu yeyote. AI ikiwashwa, maandishi husomwa na Google Gemini na mahali hutafutwa kwenye OpenStreetMap. Taarifa huhifadhiwa hadi majaribio yaanzishwe upya. Taarifa zinaenda kwa afisa wa afya wa wilaya. Tuma /stop wakati wowote kusimamisha ujumbe.\nKuripoti, tuma ujumbe MMOJA: unachoona, umri wa mtu, na mahali halisi (nyumba, mtaa, alama). Kutuma taarifa kunamaanisha umekubali.\nHii si utambuzi wa ugonjwa. Mtu akiharisha sana au hawezi kunywa, nendeni kituo cha afya kilicho karibu sasa.",
    },
    "tg_linked": {
        "en": "Linked: this chat is now {name} in {district}. RingFence messages for you will arrive here. Send /stop to unlink.",
        "pt": "Ligado: este chat é agora {name} em {district}. As mensagens do RingFence para si chegam aqui. Envie /stop para desligar.",
        "fr": "Lié : ce chat est maintenant {name} à {district}. Vos messages RingFence arriveront ici. Envoyez /stop pour délier.",
        "es": "Vinculado: este chat es ahora {name} en {district}. Sus mensajes de RingFence llegarán aquí. Envíe /stop para desvincular.",
        "sw": "Imeunganishwa: mazungumzo haya sasa ni {name} katika {district}. Ujumbe wako wa RingFence utafika hapa. Tuma /stop kutenganisha.",
    },
    "tg_link_bad": {
        "en": "That link code is wrong or has expired. Ask the district officer for a new one.",
        "pt": "Esse código de ligação está errado ou expirou. Peça um novo ao responsável distrital.",
        "fr": "Ce code de liaison est faux ou a expiré. Demandez-en un nouveau au responsable du district.",
        "es": "Ese código de vinculación es incorrecto o ha caducado. Pida uno nuevo al responsable del distrito.",
        "sw": "Namba hiyo ya kuunganisha si sahihi au imeisha muda. Omba mpya kwa afisa wa wilaya.",
    },
    "tg_stopped": {
        "en": "Stopped. RingFence will not message this chat again. Send /start to begin again.",
        "pt": "Parado. O RingFence não voltará a enviar mensagens para este chat. Envie /start para recomeçar.",
        "fr": "Arrêté. RingFence n'enverra plus de messages à ce chat. Envoyez /start pour recommencer.",
        "es": "Detenido. RingFence no volverá a escribir a este chat. Envíe /start para empezar de nuevo.",
        "sw": "Imesimamishwa. RingFence haitatuma tena ujumbe hapa. Tuma /start kuanza upya.",
    },
    "tg_help": {
        "en": "Send one message per case: what you see, the age, and the exact place. /stop stops messages. /start shows the privacy notice again.",
        "pt": "Envie uma mensagem por caso: o que vê, a idade e o local exato. /stop para as mensagens. /start mostra de novo o aviso de privacidade.",
        "fr": "Envoyez un message par cas : ce que vous voyez, l'âge et le lieu exact. /stop arrête les messages. /start réaffiche l'avis de confidentialité.",
        "es": "Envíe un mensaje por caso: lo que ve, la edad y el lugar exacto. /stop detiene los mensajes. /start muestra de nuevo el aviso de privacidad.",
        "sw": "Tuma ujumbe mmoja kwa kila kesi: unachoona, umri, na mahali halisi. /stop husimamisha ujumbe. /start huonyesha tena taarifa ya faragha.",
    },
}  # fmt: skip


def t(lang: str | None, key: str, **kw) -> str:
    table = M[key]
    return table.get(lang or "en", table["en"]).format(**kw)


def district_lang(conn: sqlite3.Connection, district_id: str) -> str:
    r = conn.execute("SELECT language FROM districts WHERE id=?", (district_id,)).fetchone()
    lang = r[0] if r else "en"
    return lang if lang in SUPPORTED else "en"
