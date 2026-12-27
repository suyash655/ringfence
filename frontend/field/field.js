// RingFence field app: the team leader's phone. Vanilla JS, no build step, works offline.
// Offline model: every tap is saved on the phone first (localStorage), then sent in batches with an
// idempotency key. A batch that was sent but whose answer was lost is re-sent with the SAME key and
// the server applies it once. The last cached door list is shown when there is no signal.
// SECURITY: all text from the server goes through esc() before innerHTML.
import { SurveyMap, esc } from "../js/map.js";

const $ = (id) => document.getElementById(id);
const LS = {
  get: (k, d) => { try { return JSON.parse(localStorage.getItem("rf." + k)) ?? d; } catch { return d; } },
  set: (k, v) => localStorage.setItem("rf." + k, JSON.stringify(v)),
  del: (k) => localStorage.removeItem("rf." + k),
};
const newKey = (p) => p + "-" + (crypto.randomUUID ? crypto.randomUUID() : Date.now().toString(36) + Math.random().toString(36).slice(2, 12));

// ---------- words (English by default; the team's district language when the officer switches it) ------------------------------------
const T = {
  en: {
    today: "Today", map: "Map", newcase: "New case", help: "Help",
    ringDay: (r, d) => `Ring ${r} · Day ${d}`, myDay: (t) => `My day · ${t}`, building: (n) => `Building ${n}`,
    homesLeft: "Homes left today", of: "of", nextHouse: "Next house", record: (n) => `Record visit at ${n}`,
    hhEst: (n) => `~${n} household${n === 1 ? "" : "s"} (estimate)`, caseHome: "CASE HOME · visit first",
    from: (src) => `from ${src}`, fromYou: "you", fromBase: "team base", fromB: (n) => `building ${n}`,
    revisitToday: "Revisit today", allDoors: (n) => `All ${n} doors on today's list`, noneLeft: "Every door on today's list has a report. Check the revisits, then tap Help to tell the officer.",
    noList: "No door list yet. The district officer sends it after approving a plan. Pull down or wait: this page checks every minute.",
    what: "What happened here?", st: { done: "Done", partial: "Partly done", locked: "Nobody home / locked", refused: "Refused", sick: "Someone is sick here", assigned: "To visit", pending: "Not listed", undo: "Not visited" },
    kitsLeave: "Kits to leave (1 per household, estimate)", save: "Save", saveNext: (n) => `Save · next is building ${n}`, back: "Back to today", undo: "Mark as not visited (undo)",
    sickWarn: "A new case will be logged here and the officer asked to re-plan the ring.",
    tiles: { done: "Homes done", hh: "Households reached (est.)", revisit: "To revisit", sick: "New sick reported" },
    ringProg: (r) => `Ring ${r}, whole team`, homesReached: (p) => `${p}% of households reached`,
    officerSays: "Message for your team", noMsg: "No messages yet.",
    sync: { off: (n) => `No signal · ${n} visit${n === 1 ? "" : "s"} saved on phone`, wait: (n) => `${n} report${n === 1 ? "" : "s"} waiting to send`, sending: "Sending…", ok: (t) => `Synced · all reports sent · ${t}`, offNone: "No signal · showing the last saved list" },
    gps: { none: "No GPS on this page (it needs https)", off: "GPS off · allow location for this page", wait: "GPS · finding you…", acc: (a) => `GPS ±${a} m`, good: "good", fair: "fair", rough: "rough: stand in the open" },
    youAre: (d) => `You are ${d} m from this door`, atDoor: "You are at this door", northUp: "North up", compassUp: "Compass",
    compassBtn: "Use compass", wakeBtn: "Keep screen on", wakeOn: "Screen stays on", wakeNo: "This phone cannot keep the screen on from a web page. Set a longer screen timeout in the phone's settings.",
    offlineSent: (n) => `${n} saved offline, then sent`, nothingWaiting: "Synced · nothing waiting to send",
    pickHouse: "Not on my list / choose…", needPlace: "Choose the house, or describe the place.",
    noServer: "No connection to the server. Check the signal and try again.",
    tooMany: "Many reports in a short time. Yours are saved and will go by themselves in a few minutes.",
    parked: (n, team) => `${n} unsent report${n === 1 ? "" : "s"} of ${team} stay on this phone. Sign in with ${team}'s code to send them.`,
    drillRules: "DRILL · synthetic cases, no real patients · record each visit from the street: do not knock or enter",
    savedPhone: "Saved on phone. It will send when there is signal.", sent: (n) => `${n} building${n === 1 ? "" : "s"} updated`, notListed: (l) => `Not in your list: ${l}`,
    signin: "Sign in", codeHelp: "Type the 8-character team code from your district officer.", codeBad: "That code is not valid. Ask your officer for a new one.",
    caseWhat: "What did you see?", casePh: "e.g. child, 3 years, watery diarrhoea since this morning", caseWhere: "Where?", synth: "Synthetic demo. Do not type real names or health data.",
    onList: "A building on my list", myGps: "My phone location", placeWords: "Describe the place", place: "e.g. behind the blue kiosk on Rua 12",
    gpsGet: "Get my location", gpsGot: (a) => `Location found (±${a} m)`, gpsBad: (a) => `Location too rough (±${a} m): the officer will place the pin`, gpsNo: "Location not available on this phone/page",
    sendCase: "Send case report", caseSent: (l, s) => `Case ${l} sent · ${s === "located" ? "the officer will draw the ring" : "the officer will place the pin"}`,
    caseQueued: "Case saved on phone. It will send when there is signal.",
    askHelp: "Ask the officer for help", helpPh: "Optional: what is wrong? (shown to the officer, never changes any building)", helpSent: "The officer has been alerted.",
    bag: "Kits left in my bag", sendBag: "Send end-of-day count", bagNote: "Shown to the officer as a message. It does not change the store count.",
    legend: "What the buttons mean", legendText: [
      ["done", "Everyone reached, kits left, water advice given."], ["partial", "Some households in the building reached."],
      ["locked", "Nobody home or the door is locked: goes on the revisit list."], ["refused", "Household said no: goes on the revisit list."],
      ["sick", "Someone has watery diarrhoea or vomiting now: a new case."]],
    signout: "Sign out of this phone", signoutWarn: (n) => `${n} report(s) are not sent yet. Sign out anyway? They will be lost.`,
    data: "DEMO · synthetic team, cases and plan · real OpenStreetMap buildings · household numbers are estimates",
    fit: "Fit", me: "Me", later: (d, r, n) => `Day ${d + 1}: ring ${r}, ${n} buildings`, comingUp: "Coming up",
    sickShort: "Sick",
    dirs: ["north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west"],
  },
  pt: {
    today: "Hoje", map: "Mapa", newcase: "Novo caso", help: "Ajuda",
    ringDay: (r, d) => `Anel ${r} · Dia ${d}`, myDay: (t) => `O meu dia · ${t}`, building: (n) => `Edifício ${n}`,
    homesLeft: "Casas que faltam hoje", of: "de", nextHouse: "Próxima casa", record: (n) => `Registar visita no ${n}`,
    hhEst: (n) => `~${n} agregado${n === 1 ? "" : "s"} (estimativa)`, caseHome: "CASA DO CASO · visitar primeiro",
    from: (src) => `a partir de ${src}`, fromYou: "si", fromBase: "base da equipa", fromB: (n) => `edifício ${n}`,
    revisitToday: "Voltar hoje", allDoors: (n) => `As ${n} portas da lista de hoje`, noneLeft: "Todas as portas da lista têm registo. Veja as revisitas e use Ajuda para avisar o oficial.",
    noList: "Ainda não há lista de portas. O oficial distrital envia-a depois de aprovar um plano. Esta página verifica a cada minuto.",
    what: "O que aconteceu aqui?", st: { done: "Feito", partial: "Parcial", locked: "Ninguém em casa / fechado", refused: "Recusou", sick: "Há alguém doente aqui", assigned: "Por visitar", pending: "Fora da lista", undo: "Não visitado" },
    kitsLeave: "Kits a deixar (1 por agregado, estimativa)", save: "Guardar", saveNext: (n) => `Guardar · próximo é o ${n}`, back: "Voltar a hoje", undo: "Marcar como não visitado (desfazer)",
    sickWarn: "Um novo caso será registado aqui e o oficial vai replanear o anel.",
    tiles: { done: "Casas feitas", hh: "Agregados alcançados (est.)", revisit: "Para revisitar", sick: "Novos doentes" },
    ringProg: (r) => `Anel ${r}, toda a equipa`, homesReached: (p) => `${p}% dos agregados alcançados`,
    officerSays: "Mensagem para a equipa", noMsg: "Ainda sem mensagens.",
    sync: { off: (n) => `Sem rede · ${n} visita${n === 1 ? "" : "s"} guardada${n === 1 ? "" : "s"} no telefone`, wait: (n) => `${n} registo${n === 1 ? "" : "s"} por enviar`, sending: "A enviar…", ok: (t) => `Sincronizado · tudo enviado · ${t}`, offNone: "Sem rede · a mostrar a última lista guardada" },
    gps: { none: "Sem GPS nesta página (precisa de https)", off: "GPS desligado · permita a localização nesta página", wait: "GPS · a procurar…", acc: (a) => `GPS ±${a} m`, good: "bom", fair: "razoável", rough: "fraco: vá para um sítio aberto" },
    youAre: (d) => `Está a ${d} m desta porta`, atDoor: "Está nesta porta", northUp: "Norte em cima", compassUp: "Bússola",
    compassBtn: "Usar bússola", wakeBtn: "Manter ecrã ligado", wakeOn: "Ecrã fica ligado", wakeNo: "Este telefone não consegue manter o ecrã ligado a partir de uma página web. Aumente o tempo de ecrã nas definições.",
    offlineSent: (n) => `${n} guardada${n === 1 ? "" : "s"} sem rede, depois enviada${n === 1 ? "" : "s"}`, nothingWaiting: "Sincronizado · nada por enviar",
    pickHouse: "Não está na lista / escolher…", needPlace: "Escolha a casa ou descreva o lugar.",
    noServer: "Sem ligação ao servidor. Verifique a rede e tente de novo.",
    tooMany: "Muitos relatos em pouco tempo. Os seus estão guardados e seguem sozinhos dentro de minutos.",
    parked: (n, team) => `${n} relato${n === 1 ? "" : "s"} por enviar de ${team} fica${n === 1 ? "" : "m"} neste telefone. Entre com o código de ${team} para enviar.`,
    drillRules: "SIMULACRO · casos sintéticos, sem doentes reais · registe cada visita da rua: não bata à porta nem entre",
    savedPhone: "Guardado no telefone. Será enviado quando houver rede.", sent: (n) => `${n} edifício${n === 1 ? "" : "s"} atualizado${n === 1 ? "" : "s"}`, notListed: (l) => `Fora da sua lista: ${l}`,
    signin: "Entrar", codeHelp: "Escreva o código da equipa (8 letras) dado pelo oficial distrital.", codeBad: "Esse código não é válido. Peça um novo ao oficial.",
    caseWhat: "O que viu?", casePh: "ex.: criança, 3 anos, diarreia aquosa desde esta manhã", caseWhere: "Onde?", synth: "Demonstração sintética. Não escreva nomes reais nem dados de saúde.",
    onList: "Um edifício da minha lista", myGps: "Localização do telefone", placeWords: "Descrever o lugar", place: "ex.: atrás da banca azul na Rua 12",
    gpsGet: "Obter a minha localização", gpsGot: (a) => `Localização encontrada (±${a} m)`, gpsBad: (a) => `Localização pouco precisa (±${a} m): o oficial vai marcar o ponto`, gpsNo: "Localização indisponível neste telefone/página",
    sendCase: "Enviar caso", caseSent: (l, s) => `Caso ${l} enviado · ${s === "located" ? "o oficial vai desenhar o anel" : "o oficial vai marcar o ponto"}`,
    caseQueued: "Caso guardado no telefone. Será enviado quando houver rede.",
    askHelp: "Pedir ajuda ao oficial", helpPh: "Opcional: o que se passa? (o oficial vê; nunca altera edifícios)", helpSent: "O oficial foi avisado.",
    bag: "Kits que restam na mochila", sendBag: "Enviar contagem do fim do dia", bagNote: "O oficial vê como mensagem. Não altera o stock do armazém.",
    legend: "O que significam os botões", legendText: [
      ["done", "Todos alcançados, kits entregues, conselho sobre a água."], ["partial", "Alguns agregados do edifício alcançados."],
      ["locked", "Ninguém em casa ou porta fechada: vai para a lista de revisitas."], ["refused", "O agregado recusou: vai para a lista de revisitas."],
      ["sick", "Alguém com diarreia aquosa ou vómitos agora: um novo caso."]],
    signout: "Sair deste telefone", signoutWarn: (n) => `${n} registo(s) ainda não enviados. Sair mesmo assim? Serão perdidos.`,
    data: "DEMO · equipa, casos e plano sintéticos · edifícios reais do OpenStreetMap · agregados são estimativas",
    fit: "Tudo", me: "Eu", later: (d, r, n) => `Dia ${d + 1}: anel ${r}, ${n} edifícios`, comingUp: "Próximos dias",
    sickShort: "Doente",
    dirs: ["norte", "nordeste", "este", "sudeste", "sul", "sudoeste", "oeste", "noroeste"],
  },
  // French, Spanish and Swahili: RingFence's own translations, NOT reviewed by native speakers (labelled in `data`).
  fr: {
    today: "Aujourd'hui", map: "Carte", newcase: "Nouveau cas", help: "Aide",
    ringDay: (r, d) => `Anneau ${r} · Jour ${d}`, myDay: (t) => `Ma journée · ${t}`, building: (n) => `Bâtiment ${n}`,
    homesLeft: "Maisons restantes aujourd'hui", of: "sur", nextHouse: "Maison suivante", record: (n) => `Enregistrer la visite au ${n}`,
    hhEst: (n) => `~${n} ménage${n === 1 ? "" : "s"} (estimation)`, caseHome: "MAISON DU CAS · à visiter en premier",
    from: (src) => `depuis ${src}`, fromYou: "vous", fromBase: "la base de l'équipe", fromB: (n) => `le bâtiment ${n}`,
    revisitToday: "À revoir aujourd'hui", allDoors: (n) => `Les ${n} portes de la liste du jour`, noneLeft: "Chaque porte de la liste a un compte rendu. Vérifiez les revisites, puis touchez Aide pour prévenir le responsable.",
    noList: "Pas encore de liste de portes. Le responsable du district l'envoie après avoir approuvé un plan. Cette page vérifie chaque minute.",
    what: "Que s'est-il passé ici ?", st: { done: "Fait", partial: "En partie", locked: "Personne / fermé", refused: "Refusé", sick: "Quelqu'un est malade ici", assigned: "À visiter", pending: "Hors liste", undo: "Non visité" },
    kitsLeave: "Kits à laisser (1 par ménage, estimation)", save: "Enregistrer", saveNext: (n) => `Enregistrer · suivant : ${n}`, back: "Retour à aujourd'hui", undo: "Marquer non visité (annuler)",
    sickWarn: "Un nouveau cas sera enregistré ici et le responsable devra replanifier l'anneau.",
    tiles: { done: "Maisons faites", hh: "Ménages atteints (est.)", revisit: "À revoir", sick: "Nouveaux malades" },
    ringProg: (r) => `Anneau ${r}, toute l'équipe`, homesReached: (p) => `${p} % des ménages atteints`,
    officerSays: "Message pour votre équipe", noMsg: "Pas encore de messages.",
    sync: { off: (n) => `Pas de réseau · ${n} visite${n === 1 ? "" : "s"} gardée${n === 1 ? "" : "s"} sur le téléphone`, wait: (n) => `${n} compte${n === 1 ? "" : "s"} rendu${n === 1 ? "" : "s"} à envoyer`, sending: "Envoi…", ok: (t) => `Tout est envoyé · ${t}`, offNone: "Pas de réseau · dernière liste enregistrée" },
    savedPhone: "Gardé sur le téléphone. Envoi dès qu'il y a du réseau.", sent: (n) => `${n} bâtiment${n === 1 ? "" : "s"} mis à jour`, notListed: (l) => `Hors de votre liste : ${l}`,
    signin: "Se connecter", codeHelp: "Tapez le code d'équipe (8 caractères) donné par le responsable du district.", codeBad: "Ce code n'est pas valide. Demandez-en un nouveau au responsable.",
    caseWhat: "Qu'avez-vous vu ?", casePh: "ex. : enfant, 3 ans, diarrhée aqueuse depuis ce matin", caseWhere: "Où ?", synth: "Démo synthétique. N'écrivez pas de vrais noms ni de données de santé.",
    onList: "Un bâtiment de ma liste", myGps: "La position du téléphone", placeWords: "Décrire le lieu", place: "ex. : derrière le kiosque bleu, rue 12",
    gpsGet: "Obtenir ma position", gpsGot: (a) => `Position trouvée (±${a} m)`, gpsBad: (a) => `Position trop imprécise (±${a} m) : le responsable placera le point`, gpsNo: "Position indisponible sur ce téléphone/cette page",
    sendCase: "Envoyer le cas", caseSent: (l, s) => `Cas ${l} envoyé · ${s === "located" ? "le responsable va tracer l'anneau" : "le responsable va placer le point"}`,
    caseQueued: "Cas gardé sur le téléphone. Envoi dès qu'il y a du réseau.",
    askHelp: "Demander de l'aide au responsable", helpPh: "Facultatif : quel est le problème ? (vu par le responsable, ne change aucun bâtiment)", helpSent: "Le responsable a été alerté.",
    bag: "Kits restants dans le sac", sendBag: "Envoyer le compte de fin de journée", bagNote: "Le responsable le voit comme un message. Le stock du magasin ne change pas.",
    legend: "Ce que veulent dire les boutons", legendText: [
      ["done", "Tout le monde atteint, kits laissés, conseils sur l'eau donnés."], ["partial", "Une partie des ménages du bâtiment atteints."],
      ["locked", "Personne ou porte fermée : va sur la liste des revisites."], ["refused", "Le ménage a refusé : va sur la liste des revisites."],
      ["sick", "Quelqu'un a une diarrhée aqueuse ou vomit maintenant : un nouveau cas."]],
    signout: "Se déconnecter de ce téléphone", signoutWarn: (n) => `${n} compte(s) rendu(s) non envoyé(s). Se déconnecter quand même ? Ils seront perdus.`,
    data: "DÉMO · équipe, cas et plan synthétiques · bâtiments réels OpenStreetMap · ménages estimés · traduction non relue par un locuteur natif",
    fit: "Tout", me: "Moi", later: (d, r, n) => `Jour ${d + 1} : anneau ${r}, ${n} bâtiments`, comingUp: "Prochains jours",
    sickShort: "Malade",
    dirs: ["nord", "nord-est", "est", "sud-est", "sud", "sud-ouest", "ouest", "nord-ouest"],
  },
  es: {
    today: "Hoy", map: "Mapa", newcase: "Caso nuevo", help: "Ayuda",
    ringDay: (r, d) => `Anillo ${r} · Día ${d}`, myDay: (t) => `Mi día · ${t}`, building: (n) => `Edificio ${n}`,
    homesLeft: "Casas que faltan hoy", of: "de", nextHouse: "Siguiente casa", record: (n) => `Registrar visita en ${n}`,
    hhEst: (n) => `~${n} hogar${n === 1 ? "" : "es"} (estimación)`, caseHome: "CASA DEL CASO · visitar primero",
    from: (src) => `desde ${src}`, fromYou: "usted", fromBase: "la base del equipo", fromB: (n) => `el edificio ${n}`,
    revisitToday: "Volver hoy", allDoors: (n) => `Las ${n} puertas de la lista de hoy`, noneLeft: "Todas las puertas de la lista tienen registro. Revise las revisitas y toque Ayuda para avisar al responsable.",
    noList: "Aún no hay lista de puertas. El responsable del distrito la envía después de aprobar un plan. Esta página revisa cada minuto.",
    what: "¿Qué pasó aquí?", st: { done: "Hecho", partial: "En parte", locked: "Nadie / cerrado", refused: "Rechazó", sick: "Hay alguien enfermo aquí", assigned: "Por visitar", pending: "Fuera de la lista", undo: "No visitado" },
    kitsLeave: "Kits a dejar (1 por hogar, estimación)", save: "Guardar", saveNext: (n) => `Guardar · sigue el ${n}`, back: "Volver a hoy", undo: "Marcar como no visitado (deshacer)",
    sickWarn: "Se registrará un caso nuevo aquí y el responsable tendrá que replanificar el anillo.",
    tiles: { done: "Casas hechas", hh: "Hogares alcanzados (est.)", revisit: "Para revisitar", sick: "Enfermos nuevos" },
    ringProg: (r) => `Anillo ${r}, todo el equipo`, homesReached: (p) => `${p}% de los hogares alcanzados`,
    officerSays: "Mensaje para su equipo", noMsg: "Aún no hay mensajes.",
    sync: { off: (n) => `Sin señal · ${n} visita${n === 1 ? "" : "s"} guardada${n === 1 ? "" : "s"} en el teléfono`, wait: (n) => `${n} registro${n === 1 ? "" : "s"} por enviar`, sending: "Enviando…", ok: (t) => `Todo enviado · ${t}`, offNone: "Sin señal · última lista guardada" },
    savedPhone: "Guardado en el teléfono. Se enviará cuando haya señal.", sent: (n) => `${n} edificio${n === 1 ? "" : "s"} actualizado${n === 1 ? "" : "s"}`, notListed: (l) => `Fuera de su lista: ${l}`,
    signin: "Entrar", codeHelp: "Escriba el código del equipo (8 caracteres) que le dio el responsable del distrito.", codeBad: "Ese código no es válido. Pida uno nuevo al responsable.",
    caseWhat: "¿Qué vio?", casePh: "p. ej.: niño, 3 años, diarrea acuosa desde esta mañana", caseWhere: "¿Dónde?", synth: "Demo sintética. No escriba nombres reales ni datos de salud.",
    onList: "Un edificio de mi lista", myGps: "La ubicación del teléfono", placeWords: "Describir el lugar", place: "p. ej.: detrás del quiosco azul, calle 12",
    gpsGet: "Obtener mi ubicación", gpsGot: (a) => `Ubicación encontrada (±${a} m)`, gpsBad: (a) => `Ubicación poco precisa (±${a} m): el responsable marcará el punto`, gpsNo: "Ubicación no disponible en este teléfono/página",
    sendCase: "Enviar caso", caseSent: (l, s) => `Caso ${l} enviado · ${s === "located" ? "el responsable trazará el anillo" : "el responsable marcará el punto"}`,
    caseQueued: "Caso guardado en el teléfono. Se enviará cuando haya señal.",
    askHelp: "Pedir ayuda al responsable", helpPh: "Opcional: ¿qué pasa? (lo ve el responsable; nunca cambia edificios)", helpSent: "Se avisó al responsable.",
    bag: "Kits que quedan en la mochila", sendBag: "Enviar el conteo del final del día", bagNote: "El responsable lo ve como mensaje. No cambia el stock del almacén.",
    legend: "Qué significan los botones", legendText: [
      ["done", "Todos alcanzados, kits entregados, consejo sobre el agua."], ["partial", "Algunos hogares del edificio alcanzados."],
      ["locked", "Nadie en casa o puerta cerrada: va a la lista de revisitas."], ["refused", "El hogar se negó: va a la lista de revisitas."],
      ["sick", "Alguien con diarrea acuosa o vómitos ahora: un caso nuevo."]],
    signout: "Salir de este teléfono", signoutWarn: (n) => `${n} registro(s) sin enviar. ¿Salir de todos modos? Se perderán.`,
    data: "DEMO · equipo, casos y plan sintéticos · edificios reales de OpenStreetMap · hogares estimados · traducción no revisada por hablantes nativos",
    fit: "Todo", me: "Yo", later: (d, r, n) => `Día ${d + 1}: anillo ${r}, ${n} edificios`, comingUp: "Próximos días",
    sickShort: "Enfermo",
    dirs: ["norte", "noreste", "este", "sureste", "sur", "suroeste", "oeste", "noroeste"],
  },
  sw: {
    today: "Leo", map: "Ramani", newcase: "Kesi mpya", help: "Msaada",
    ringDay: (r, d) => `Mzunguko ${r} · Siku ${d}`, myDay: (t) => `Siku yangu · ${t}`, building: (n) => `Jengo ${n}`,
    homesLeft: "Nyumba zilizobaki leo", of: "kati ya", nextHouse: "Nyumba inayofuata", record: (n) => `Rekodi ziara kwenye ${n}`,
    hhEst: (n) => `~kaya ${n} (makadirio)`, caseHome: "NYUMBA YA KESI · tembelea kwanza",
    from: (src) => `kutoka ${src}`, fromYou: "wewe", fromBase: "kituo cha timu", fromB: (n) => `jengo ${n}`,
    revisitToday: "Rudi leo", allDoors: (n) => `Milango yote ${n} ya orodha ya leo`, noneLeft: "Kila mlango kwenye orodha una ripoti. Angalia za kurudia, kisha bonyeza Msaada kumjulisha afisa.",
    noList: "Bado hakuna orodha ya milango. Afisa wa wilaya huituma baada ya kuidhinisha mpango. Ukurasa huu unakagua kila dakika.",
    what: "Nini kilitokea hapa?", st: { done: "Imekamilika", partial: "Sehemu", locked: "Hakuna mtu / imefungwa", refused: "Amekataa", sick: "Kuna mgonjwa hapa", assigned: "Ya kutembelea", pending: "Haiko kwenye orodha", undo: "Haijatembelewa" },
    kitsLeave: "Vifaa vya kuacha (1 kwa kaya, makadirio)", save: "Hifadhi", saveNext: (n) => `Hifadhi · linalofuata ni ${n}`, back: "Rudi kwa leo", undo: "Weka kama haijatembelewa (tendua)",
    sickWarn: "Kesi mpya itasajiliwa hapa na afisa ataombwa kupanga upya mzunguko.",
    tiles: { done: "Nyumba zilizokamilika", hh: "Kaya zilizofikiwa (makadirio)", revisit: "Za kurudia", sick: "Wagonjwa wapya" },
    ringProg: (r) => `Mzunguko ${r}, timu nzima`, homesReached: (p) => `${p}% ya kaya zimefikiwa`,
    officerSays: "Ujumbe kwa timu yako", noMsg: "Bado hakuna ujumbe.",
    sync: { off: (n) => `Hakuna mtandao · ziara ${n} zimehifadhiwa kwenye simu`, wait: (n) => `Ripoti ${n} zinasubiri kutumwa`, sending: "Inatuma…", ok: (t) => `Ripoti zote zimetumwa · ${t}`, offNone: "Hakuna mtandao · orodha ya mwisho iliyohifadhiwa" },
    savedPhone: "Imehifadhiwa kwenye simu. Itatumwa mtandao ukipatikana.", sent: (n) => `Majengo ${n} yamesasishwa`, notListed: (l) => `Hayako kwenye orodha yako: ${l}`,
    signin: "Ingia", codeHelp: "Andika namba ya timu (herufi 8) uliyopewa na afisa wa wilaya.", codeBad: "Namba hiyo si sahihi. Omba mpya kwa afisa.",
    caseWhat: "Uliona nini?", casePh: "mf.: mtoto, miaka 3, kuhara maji tangu asubuhi", caseWhere: "Wapi?", synth: "Onyesho la majaribio. Usiandike majina halisi wala taarifa za afya.",
    onList: "Jengo kwenye orodha yangu", myGps: "Mahali pa simu yangu", placeWords: "Eleza mahali", place: "mf.: nyuma ya kibanda cha bluu, mtaa wa 12",
    gpsGet: "Pata mahali nilipo", gpsGot: (a) => `Mahali pamepatikana (±${a} m)`, gpsBad: (a) => `Mahali si sahihi vya kutosha (±${a} m): afisa ataweka alama`, gpsNo: "Mahali hapapatikani kwenye simu/ukurasa huu",
    sendCase: "Tuma kesi", caseSent: (l, s) => `Kesi ${l} imetumwa · ${s === "located" ? "afisa ataweka mzunguko" : "afisa ataweka alama"}`,
    caseQueued: "Kesi imehifadhiwa kwenye simu. Itatumwa mtandao ukipatikana.",
    askHelp: "Omba msaada kwa afisa", helpPh: "Si lazima: kuna tatizo gani? (afisa ataona; haibadilishi jengo lolote)", helpSent: "Afisa amearifiwa.",
    bag: "Vifaa vilivyobaki kwenye mkoba", sendBag: "Tuma hesabu ya mwisho wa siku", bagNote: "Afisa ataona kama ujumbe. Haibadilishi akiba ya ghala.",
    legend: "Maana ya vitufe", legendText: [
      ["done", "Wote wamefikiwa, vifaa vimeachwa, ushauri wa maji umetolewa."], ["partial", "Baadhi ya kaya za jengo zimefikiwa."],
      ["locked", "Hakuna mtu au mlango umefungwa: inaenda kwenye orodha ya kurudia."], ["refused", "Kaya imekataa: inaenda kwenye orodha ya kurudia."],
      ["sick", "Mtu anaharisha maji au anatapika sasa: kesi mpya."]],
    signout: "Toka kwenye simu hii", signoutWarn: (n) => `Ripoti ${n} bado hazijatumwa. Utoke hata hivyo? Zitapotea.`,
    data: "DEMO · timu, kesi na mpango wa kubuni · majengo halisi ya OpenStreetMap · kaya ni makadirio · tafsiri haijakaguliwa na wazungumzaji asilia",
    fit: "Yote", me: "Mimi", later: (d, r, n) => `Siku ${d + 1}: mzunguko ${r}, majengo ${n}`, comingUp: "Siku zijazo",
    sickShort: "Mgonjwa",
    dirs: ["kaskazini", "kaskazini-mashariki", "mashariki", "kusini-mashariki", "kusini", "kusini-magharibi", "magharibi", "kaskazini-magharibi"],
  },
};
// Language: the phone's own choice if the leader tapped one, else the team's district language.
let L = T[LS.get("lang", null)] || T.en;
const langOf = (dict) => Object.keys(T).find((k) => T[k] === dict) || "en";
// Words added for field tests exist in English and Portuguese; other languages fall back to English.
const tx = (k, ...a) => { const v = L[k] ?? T.en[k]; return typeof v === "function" ? v(...a) : v; };

// ---------- icons (each button = icon + word) ------------------------------------------------------
const I = {
  done: '<svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3"><path d="M4 12.5l5 5L20 6.5"/></svg>',
  partial: '<svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><circle cx="12" cy="12" r="9"/><path d="M12 3a9 9 0 0 1 0 18z" fill="currentColor"/></svg>',
  locked: '<svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><rect x="5" y="11" width="14" height="10"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/></svg>',
  refused: '<svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><circle cx="12" cy="12" r="9"/><path d="M5.6 5.6l12.8 12.8"/></svg>',
  sick: '<svg width="30" height="30" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><path d="M12 3l10 18H2z"/><path d="M12 10v5M12 18v.5"/></svg>',
  undo: '<svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><path d="M9 14L4 9l5-5"/><path d="M4 9h11a5 5 0 0 1 0 10h-3"/></svg>',
  home: '<svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 11l9-7 9 7v9H3z"/></svg>',
  map: '<svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="8.5"/><circle cx="12" cy="12" r="3" fill="currentColor"/></svg>',
  plus: '<svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><path d="M12 4v16M4 12h16"/></svg>',
  help: '<svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="9"/><path d="M9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.6.3-1 .9-1 1.6v.6M12 17.5v.5"/></svg>',
  cloud: '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M7 18h10a4 4 0 0 0 .5-8A6 6 0 0 0 6 10.5 3.8 3.8 0 0 0 7 18z"/><path d="M3 3l18 18"/></svg>',
  check: '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3"><path d="M4 12.5l5 5L20 6.5"/></svg>',
  pin: '<svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 22s7-7 7-12a7 7 0 0 0-14 0c0 5 7 12 7 12z"/><circle cx="12" cy="10" r="2.5"/></svg>',
  send: '<svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><path d="M3 12l18-8-7 18-3-7z"/></svg>',
  out: '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M15 4h5v16h-5M10 8l-4 4 4 4M6 12h10"/></svg>',
  arrow: '<svg width="58" height="58" viewBox="0 0 24 24"><path d="M12 2l7 9h-4.5v11h-5V11H5z" fill="#E4570B"/></svg>',
};

// ---------- state -------------------------------------------------------------------------------------
const S = {
  view: "today", visit: null, pick: null, caseMode: "list", gps: null, map: null,
  today: LS.get("today", null), msgs: LS.get("msgs", []),
  queue: LS.get("queue", []),          // taps not yet in a batch: [{building, status, at}]
  inflight: LS.get("inflight", null),  // the batch being sent: {key, visits, help, note, stock_left}
  extras: LS.get("extras", []),        // HELP and bag counts waiting: [{help, note} | {stock_left}]
  cases: LS.get("cases", []),          // new-case reports waiting: [{key, ...}]
  caseDraft: LS.get("caseDraft", ""), casePlace: LS.get("casePlace", ""),
  waitUntil: 0,                        // the server asked for a pause (too many reports in a short time)
  owner: LS.get("owner", null) || (LS.get("today", null)?.team ?? null),
  parked: LS.get("parked", {}),        // unsent reports of another team that used this phone: {team_id: {...}}
  lastSent: LS.get("lastSent", null), online: navigator.onLine, sending: false,
  gpsErr: null, gpsWatch: null, heading: null, navTarget: null, lastNav: 0,  // live GPS + compass for "you are N m from this door"
  wakeWanted: LS.get("wake", false), wakeLock: null,
  // Remembered on the phone so a first visit shows the sign-in form without asking the server (no 401 noise).
  signedIn: LS.get("signedIn", LS.get("today", null) !== null),
};
// The app can be open in two tabs. What waits to be sent lives in the phone's storage, not in one tab's
// memory: every change reads it first, so a tab never writes over what the other one saved.
const WAITING = { queue: () => [], inflight: () => null, extras: () => [], cases: () => [], parked: () => ({}),
  owner: () => null };  // the team whose reports these are: {id, name}
const reread = () => { for (const k in WAITING) S[k] = LS.get(k, WAITING[k]()); };
const change = (fn) => { reread(); const out = fn(); for (const k in WAITING) LS.set(k, S[k]); return out; };
// doors (a changed answer is still one door) + HELP / bag counts + new cases
const pendingVisits = () => new Set([...(S.inflight?.visits || []), ...S.queue].map((v) => v.building)).size
  + (S.inflight && !S.inflight.visits.length ? 1 : 0) + S.extras.length + S.cases.length;

async function api(path, body) {
  const r = await fetch(path, body === undefined ? { credentials: "same-origin" } :
    { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const data = r.status === 204 ? null : await r.json().catch(() => null);
  if (r.status === 401 && !path.endsWith("/login")) { S.signedIn = false; LS.set("signedIn", false); render(); }
  if (!r.ok) { const e = new Error(data?.error?.message || r.statusText); e.status = r.status; e.code = data?.error?.code; throw e; }
  return data;
}

function toast(msg, ok = true) {
  document.querySelectorAll(".toast-f").forEach((t) => t.remove());
  const t = document.createElement("div");
  t.className = "toast-f" + (ok ? " ok" : "");
  t.setAttribute("role", "status");
  t.textContent = msg;
  document.body.appendChild(t);
  setTimeout(() => t.remove(), 4200);
}

// effective status = server status overlaid with taps not yet confirmed by the server
function statusOf(t) {
  let s = t.status;
  for (const v of [...(S.inflight?.visits || []), ...S.queue]) if (v.building === t.building) s = v.status === "undo" ? "assigned" : v.status;
  return s;
}
const isQueued = (b) => [...(S.inflight?.visits || []), ...S.queue].some((v) => v.building === b);
const open = (s) => s === "assigned" || s === "pending";

// ---------- geometry for "40 m north-east" --------------------------------------------------------------
function distBearing(a, b) {
  const R = 6371000, r = Math.PI / 180;
  const dLat = (b[0] - a[0]) * r, dLon = (b[1] - a[1]) * r;
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(a[0] * r) * Math.cos(b[0] * r) * Math.sin(dLon / 2) ** 2;
  const d = 2 * R * Math.asin(Math.sqrt(h));
  const y = Math.sin(dLon) * Math.cos(b[0] * r);
  const x = Math.cos(a[0] * r) * Math.sin(b[0] * r) - Math.sin(a[0] * r) * Math.cos(b[0] * r) * Math.cos(dLon);
  return [d, (Math.atan2(y, x) / r + 360) % 360];
}
function origin() {
  if (S.gps && Date.now() - S.gps.t < 120000 && S.gps.acc <= 60) return { p: [S.gps.lat, S.gps.lon], src: L.fromYou };
  const lastB = LS.get("lastBuilding", null);
  const t = lastB && allTargets().find((x) => x.building === lastB);
  if (t) return { p: [t.lat, t.lon], src: L.fromB(t.building) };
  return { p: S.today.team.base, src: L.fromBase };
}
const allTargets = () => (S.today ? [...S.today.today, ...S.today.revisit] : []);

// ---------- sending -------------------------------------------------------------------------------------
// One sender at a time, over all tabs of this phone. When another tab is already sending, it takes this
// tab's reports along (they are in the shared storage); if it just missed them, the 15 s timer does.
const alone = (fn) => (navigator.locks ? navigator.locks.request("rf-send", { ifAvailable: true }, (lock) => (lock ? fn() : false)) : fn());

async function flush() {
  if (S.sending || !S.signedIn || Date.now() < S.waitUntil) return;
  reread();
  if (!pendingVisits()) return renderSync();
  S.sending = true; renderSync();
  try {
    const sent = await alone(async () => {
      do await sendNext(); while (S.queue.length || S.inflight || S.extras.length || S.cases.length);
      return true;
    });
    if (sent) {
      S.lastSent = new Date().toISOString(); LS.set("lastSent", S.lastSent);
      S.online = true;
      await loadToday();
    }
  } catch (e) {
    if (!e.status) S.online = false; // network error: keep everything, try again later
    if (e.code === "wrong_team") await loadToday();
    if (e.status === 429) { S.waitUntil = Date.now() + 60000; toast(tx("tooMany"), false); }
  } finally { S.sending = false; renderSync(); }
}

// Sends one batch of doors (or one HELP / bag count), then the reports of sick people. Throws when
// something has to wait. A batch leaves the phone only when the server answered for THAT batch (its key).
async function sendNext() {
  change(() => {
    if (!S.inflight && S.queue.length) S.inflight = { key: newKey("r"), visits: S.queue.splice(0, 60) };
    if (!S.inflight && S.extras.length) S.inflight = { key: newKey("r"), visits: [], ...S.extras.shift() };
  });
  const answered = (b) => change(() => { if (S.inflight?.key === b.key) S.inflight = null; });
  let held = null; // a refused door report must not hold back a report of a sick person
  if (S.inflight) {
    const b = S.inflight;
    let r = null;
    try { r = await api("/api/field/report", { ...b, team_id: S.owner?.id }); } catch (e) {
      if (e.status === 429) { change(() => { if (S.inflight?.key === b.key) S.inflight.key = newKey("r"); }); throw e; } // blocked = nothing applied; new key, and a pause below
      // refused for a reason the officer can fix (e.g. no team leader): say so, keep the visits, try again
      if (e.code === "wrong_team") throw e; // the phone was handed over: flush() puts these aside
      if (e.status === 409) { toast(e.message, false); held = e; }
      else {
        if (e.status >= 400 && e.status < 500 && e.status !== 401) { toast(e.message, false); answered(b); }
        throw e;
      }
    }
    if (r) {
      answered(b);
      const refused = new Set((r.rejected || []).map((x) => x.building));
      const off = new Set(b.visits.filter((v) => v.offline && !refused.has(v.building)).map((v) => v.building)).size;
      if (off) LS.set("offlineSynced", LS.get("offlineSynced", 0) + off);
      if (!r.duplicate) {
        const n = (r.applied || []).length;
        if (b.visits.length) toast(L.sent(n) + ((r.rejected || []).length ? " · " + L.notListed(r.rejected.map((x) => x.building).join(" ")) : ""), !(r.rejected || []).length);
        else if (b.help) toast(L.helpSent);
      }
    }
  }
  while (S.cases.length) {
    const c = S.cases[0];
    const done = () => change(() => { S.cases = S.cases.filter((x) => x.key !== c.key); });
    let r;
    try { r = await api("/api/field/case", { ...c, team_id: S.owner?.id }); } catch (e) {
      if (e.status !== 400 && e.status !== 422) throw e;
      // refused as written: hand the words back to the leader, and let the reports behind it through
      done();
      const typing = LS.get("caseDraft", ""); // words of another report being written now stay too
      S.caseDraft = [c.description, typing].filter(Boolean).join(" | ").slice(0, 500); LS.set("caseDraft", S.caseDraft);
      if ($("c-desc")) $("c-desc").value = S.caseDraft;
      toast(e.message, false);
      continue;
    }
    done();
    if (r.label) toast(L.caseSent(r.label, r.status));
  }
  if (held) throw held;
}

async function loadToday() {
  try {
    const [d, m] = await Promise.all([api("/api/field/today"), api("/api/field/messages")]);
    switchTeam({ team_id: d.team.id, name: d.team.name }); // whoever is signed in now: never mix two teams
    S.today = d; S.msgs = m.items; S.online = true; S.signedIn = true; LS.set("signedIn", true);
    if (!LS.get("lang", null) && T[d.team.language]) L = T[d.team.language];
    LS.set("today", d); LS.set("msgs", m.items);
  } catch (e) { if (!e.status) S.online = false; }
  // The refresh runs by itself every minute: never pull a form away from someone who is typing in it.
  const at = document.activeElement;
  if (S.signedIn && $("f-main").contains(at) && /^(TEXTAREA|INPUT|SELECT)$/.test(at.tagName)) return renderSync();
  render();
}

// ---------- rendering -------------------------------------------------------------------------------------
function renderSync() {
  const el = $("f-sync"), n = pendingVisits();
  el.classList.remove("hidden", "ok", "busy");
  const hm = (iso) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  if (S.sending) { el.classList.add("busy"); el.innerHTML = I.send + esc(L.sync.sending); }
  else if (!S.online) el.innerHTML = I.cloud + esc(n ? L.sync.off(n) : L.sync.offNone);
  else if (n) el.innerHTML = I.cloud + esc(L.sync.wait(n));
  else if (S.lastSent) {
    const off = LS.get("offlineSynced", 0);
    el.classList.add("ok"); el.innerHTML = I.check + esc(L.sync.ok(hm(S.lastSent)) + (off ? " · " + tx("offlineSent", off) : ""));
  } else if (S.signedIn) { el.classList.add("ok"); el.innerHTML = I.check + esc(tx("nothingWaiting")); }
  else el.classList.add("hidden");
  const dot = document.querySelector(".tabbar .dot");
  if (dot) { dot.textContent = n; dot.classList.toggle("hidden", !n); }
}

function tabs() {
  const items = [["today", I.home, L.today], ["map", I.map, L.map], ["case", I.plus, L.newcase], ["help", I.help, L.help]];
  $("f-tabs").innerHTML = items.map(([k, ic, w]) => `<button data-view="${k}" class="${S.view === k || (k === "today" && S.view === "visit") ? "on" : ""}">${ic}<span>${esc(w)}</span>${k === "today" ? '<span class="dot hidden"></span>' : ""}</button>`).join("");
  $("f-tabs").querySelectorAll("button").forEach((b) => (b.onclick = () => go(b.dataset.view)));
}

function go(view, extra = {}) { Object.assign(S, { view, ...extra }); render(); scrollTo(0, 0); }

function render() {
  document.documentElement.lang = langOf(L);
  const teamLang = S.today?.team?.language;
  document.querySelectorAll("[data-lang]").forEach((b) => {
    b.classList.toggle("on", T[b.dataset.lang] === L);
    b.hidden = !["en", teamLang, langOf(L)].includes(b.dataset.lang); // English + the team's language
  });
  const drill = S.signedIn && S.today?.drill;
  $("f-demo").textContent = drill ? tx("drillRules") : L.data;
  $("f-demo").classList.toggle("drill", !!drill);
  S.navTarget = null;
  renderGps();
  if (!S.signedIn) return renderLogin();
  startGps();
  $("f-tabs").classList.remove("hidden");
  tabs();
  renderSync();
  if (!S.today) { $("f-main").innerHTML = '<div class="empty">…</div>'; return; }
  ({ today: renderToday, visit: renderVisit, map: renderMap, case: renderCase, help: renderHelp })[S.view]();
}

function renderLogin() {
  $("f-tabs").classList.add("hidden");
  $("f-sync").classList.add("hidden");
  $("f-title").textContent = "RingFence";
  $("f-main").innerHTML = `<div class="screen"><div class="lbl">${esc(L.signin)}</div>
    <p>${esc(L.codeHelp)}</p>
    <form id="lg"><input class="code-in" id="lg-code" type="text" maxlength="9" autocomplete="one-time-code" autocapitalize="characters" spellcheck="false" placeholder="XXXX-XXXX" aria-label="Team code" required>
    <button class="btn-x primary" type="submit">${I.check}${esc(L.signin)}</button></form>
    <p class="note" id="lg-err"></p></div>`;
  $("lg").onsubmit = (e) => { e.preventDefault(); signIn($("lg-code").value); };
}

// A phone can be handed to another team with reports still waiting. They belong to the team that made
// them: keep them aside on the phone, and send them when that team signs in here again.
function switchTeam({ team_id: id, name }) {
  if (!id) return;
  change(() => {
    const old = S.owner || S.today?.team;
    if (old && old.id !== id) {
      const n = pendingVisits();
      if (n) {
        // the batch being sent keeps its key: if the server already has it, it is not counted twice
        S.parked[old.id] = { queue: S.queue, inflight: S.inflight, extras: S.extras, cases: S.cases };
        toast(tx("parked", n, old.name), false);
      }
      Object.assign(S, { queue: [], inflight: null, extras: [], cases: [], today: null, msgs: [] });
      LS.del("today");
    }
    const back = S.parked[id];
    if (back) {
      if (S.inflight && back.inflight) S.queue = [...back.inflight.visits, ...S.queue];
      else S.inflight = S.inflight || back.inflight || null;
      S.queue = [...back.queue, ...S.queue]; S.extras = [...back.extras, ...S.extras]; S.cases = [...back.cases, ...S.cases];
      delete S.parked[id];
    }
    S.owner = { id, name: name || (S.owner?.id === id ? S.owner.name : "") };
  });
}

async function signIn(code) {
  try {
    await logoutDue(); // the old session first: its answer must not arrive later and end the new one
    const who = await api("/api/field/login", { code });
    LS.del("logoutDue");
    S.signedIn = true;
    switchTeam(who);
    await loadToday();
    flush();
  } catch (e) {
    const el = $("lg-err");
    if (el) el.textContent = e.status === 401 || e.status === 422 ? L.codeBad : e.status ? e.message : tx("noServer");
  }
}

function renderToday() {
  const d = S.today;
  const list = d.today;
  const ringLabel = list[0]?.ring || d.rings[0]?.label || "–";
  $("f-title").textContent = L.ringDay(ringLabel, d.day_index + 1);
  if (!d.plan || !list.length) {
    $("f-main").innerHTML = `<div class="screen"><div class="lbl">${esc(d.team.name)}</div><div class="empty">${esc(L.noList)}</div>${dayBlock(d)}</div>`;
    return;
  }
  const left = list.filter((t) => open(statusOf(t)));
  const next = left[0];
  const revisit = allTargets().filter((t) => ["locked", "refused"].includes(statusOf(t)));
  let nextHtml = `<div class="empty">${esc(L.noneLeft)}</div>`;
  if (next) {
    nextHtml = `<div class="next"><div class="arrow">${ARROW(64)}<span class="nav-mode" id="nav-mode"></span></div>
      <div class="info"><h2>${esc(L.building(next.building))}</h2><p class="nav-d" id="nav-text"></p><p class="note" id="nav-sub"></p>
      <p>${esc(L.hhEst(next.households))}</p>${next.is_index ? `<p class="note sig"><b>${esc(L.caseHome)}</b></p>` : ""}</div></div>
      <button class="btn-x primary" id="go-next">${I.done}${esc(L.record(next.building))}</button>`;
  }
  $("f-main").innerHTML = `<div class="screen">
    <div class="lbl">${esc(L.homesLeft)}</div>
    <div class="big">${left.length}<small>${esc(L.of)} ${list.length}</small></div>
    <div class="lbl">${esc(L.nextHouse)}</div>${nextHtml}
    ${revisit.length ? `<p style="margin-top:16px;border-top:var(--hair);padding-top:12px"><b>${esc(L.revisitToday)}:</b> ${revisit.map((t) => `${t.building} (${esc(L.st[statusOf(t)])})`).join(", ")}</p>` : ""}
    <div class="lbl">${esc(L.allDoors(list.length))}</div>
    <ul class="doors">${[...list, ...d.revisit.filter((t) => !list.includes(t))].map((t) => {
      const s = statusOf(t);
      return `<li data-b="${t.building}"><div><b>${t.building}</b><span class="m">${esc(L.hhEst(t.households))} · ${esc(t.ring)}${t.is_index ? " · " + esc(L.caseHome.split(" ·")[0]) : ""}</span></div>
        <span class="chip ${esc(s)}${isQueued(t.building) ? " queued" : ""}">${esc(L.st[s] || s)}</span></li>`;
    }).join("")}</ul>
    ${d.later.length ? `<div class="lbl">${esc(L.comingUp)}</div>${d.later.map((l) => `<p class="note">${esc(L.later(l.day, l.ring, l.buildings))}</p>`).join("")}` : ""}
    ${dayBlock(d)}</div>`;
  if ($("go-next")) $("go-next").onclick = () => go("visit", { visit: next.building, pick: null });
  S.navTarget = next || null;
  updateNav();
  $("f-main").querySelectorAll("[data-b]").forEach((li) => (li.onclick = () => go("visit", { visit: +li.dataset.b, pick: null })));
}

// "My day": own contribution, ring progress for the whole team, the officer's latest message
function dayBlock(d) {
  const mine = allTargets();
  const done = mine.filter((t) => statusOf(t) === "done");
  const hh = done.reduce((a, t) => a + t.households, 0);
  const rev = mine.filter((t) => ["locked", "refused"].includes(statusOf(t))).length;
  const sick = mine.filter((t) => statusOf(t) === "sick").length;
  const msg = S.msgs.find((m) => m.direction === "out");
  return `<div class="lbl" style="margin-top:28px">${esc(L.myDay(d.team.name))}</div>
    <div class="tiles"><div class="tile"><div class="k">${esc(L.tiles.done)}</div><div class="v">${done.length}</div></div>
      <div class="tile"><div class="k">${esc(L.tiles.hh)}</div><div class="v">${hh}</div></div>
      <div class="tile"><div class="k">${esc(L.tiles.revisit)}</div><div class="v">${rev}</div></div>
      <div class="tile${sick ? " warn" : ""}"><div class="k">${esc(L.tiles.sick)}</div><div class="v">${sick}</div></div></div>
    ${d.rings.map((r) => { const p = r.households ? Math.round((100 * r.hh_done) / r.households) : 0;
      return `<div class="lbl">${esc(L.ringProg(r.label))}</div><div class="prog"><span>${esc(L.homesReached(p))}</span><span class="note">${r.hh_done} / ${r.households}</span></div><div class="pbar"><span style="width:${p}%"></span></div>`; }).join("")}
    <div class="lbl">${esc(L.officerSays)}</div>
    ${msg ? `<div class="msgbox"><div class="from">${esc(msg.party)} · ${esc(new Date(msg.created_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }))}</div><p>${esc(msg.body)}</p></div>` : `<p class="note">${esc(L.noMsg)}</p>`}`;
}

function renderVisit() {
  const t = allTargets().find((x) => x.building === S.visit);
  if (!t) return go("today");
  $("f-title").textContent = L.building(t.building);
  const cur = statusOf(t);
  const pick = S.pick;
  const left = S.today.today.filter((x) => x.building !== t.building && open(statusOf(x)));
  const choice = (k) => `<button class="choice ${k}${pick === k ? " on" : ""}" data-s="${k}" aria-pressed="${pick === k}">${I[k]}<span>${esc(L.st[k])}</span></button>`;
  $("f-main").innerHTML = `<div class="screen">
    <div class="navbig"><div class="arrow">${ARROW(96)}<span class="nav-mode" id="nav-mode"></span></div><div><p class="nav-d" id="nav-text"></p><p class="note" id="nav-sub"></p></div></div>
    ${t.is_index ? `<p class="note sig"><b>${esc(L.caseHome)}</b></p>` : ""}
    <div class="lbl">${esc(L.what)}</div>
    <div class="choices${pick ? " picked" : ""}">${["done", "locked", "partial", "refused", "sick"].map(choice).join("")}</div>
    ${pick === "sick" ? `<p class="note sig">${esc(L.sickWarn)}</p>` : ""}
    <div class="hh"><span>${esc(L.kitsLeave)}</span><b>~${t.households}</b></div>
    <p class="note">${esc(t.ring)} · ${esc(L.st[cur] || cur)}${isQueued(t.building) ? " · " + esc(L.sync.wait(1)) : ""}</p>
    <button class="btn-x dark" id="v-save" ${pick ? "" : "disabled"}>${I.check}${esc(left.length && pick ? L.saveNext(left[0].building) : L.save)}</button>
    ${!open(cur) ? `<button class="btn-x" id="v-undo">${I.undo}${esc(L.undo)}</button>` : ""}
    <button class="btn-x" id="v-back">${I.home}${esc(L.back)}</button></div>`;
  $("f-main").querySelectorAll("[data-s]").forEach((b) => (b.onclick = () => { S.pick = b.dataset.s; renderVisit(); }));
  $("v-save").onclick = () => record(t.building, S.pick);
  if ($("v-undo")) $("v-undo").onclick = () => record(t.building, "undo");
  $("v-back").onclick = () => go("today");
  S.navTarget = t;
  updateNav();
}

function record(building, status) {
  // the phone's own fix goes with the visit (if fresh), and whether it was saved without signal
  const v = { building, status, at: new Date().toISOString(), offline: !navigator.onLine || !S.online };
  if (S.gps && Date.now() - S.gps.t < 60000) Object.assign(v, { lat: S.gps.lat, lon: S.gps.lon, accuracy_m: S.gps.acc });
  change(() => S.queue.push(v));
  LS.set("lastBuilding", building);
  if (!navigator.onLine || !S.online) toast(L.savedPhone);
  go("today");
  flush();
}

function renderMap() {
  const d = S.today;
  $("f-title").textContent = L.map;
  $("f-main").innerHTML = `<div class="screen"><div class="f-map" id="fm"><div class="tools"><button id="m-me" aria-label="${esc(L.me)}">${I.pin}</button><button id="m-fit" aria-label="${esc(L.fit)}">${I.map}</button></div>
    <div class="legend"><span><i style="background:var(--done)"></i>${esc(L.st.done)}</span><span><i style="background:#EEE9DD"></i>${esc(L.st.assigned)}</span>
    <span><i style="background:transparent"></i>${esc(L.st.locked.split(" /")[0])}</span><span><i style="background:var(--signal)"></i>${esc(L.sickShort)}</span></div></div>
    <p class="note">${esc(L.data)}</p></div>`;
  const m = new SurveyMap($("fm"), d.district.bbox, { label: "Map of your door list" });
  S.map = m;
  const mine = allTargets();
  const cls = { done: "st-done", partial: "st-partial", locked: "st-locked", refused: "st-refused", sick: "st-sick", assigned: "st-assigned", pending: "st-pending" };
  const draw = (area) => {
    m.setBuildings([...(area || []).map((c) => ({ coords: c, cls: "b-out" })), ...mine.map((t) => ({ coords: t.coords, cls: cls[statusOf(t)] || "st-pending" }))]);
    const next = d.today.find((t) => open(statusOf(t)));
    if (next) {
      const p = document.createElementNS("http://www.w3.org/2000/svg", "path");
      p.setAttribute("class", "bld-next");
      p.setAttribute("d", next.coords.map(([lo, la], i) => (i ? "L" : "M") + m.project(lo, la).map((v) => v.toFixed(1)).join(" ")).join("") + "Z");
      m.gBuild.appendChild(p);
    }
  };
  const areaKey = "area:" + (d.district.id || "munhava");
  draw(LS.get(areaKey, null));
  m.setRings(d.rings.map((r) => ({ lat: r.lat, lon: r.lon, radius_m: r.radius_m, state: r.state, label: r.label, key: r.id })));
  // fit to the team's own doors (they are a small part of the 150 m ring)
  const fit = () => {
    const pts = (d.today.length ? d.today : allTargets()).map((t) => m.project(t.lon, t.lat));
    if (!pts.length) { const r = d.rings[0]; if (r) m.fitTo(...m.project(r.lon, r.lat), r.radius_m * 0.9); return; }
    const cx = pts.reduce((a, p) => a + p[0], 0) / pts.length, cy = pts.reduce((a, p) => a + p[1], 0) / pts.length;
    m.fitTo(cx, cy, Math.max(35, ...pts.map((p) => Math.hypot(p[0] - cx, p[1] - cy))) / 1.1);
  };
  fit();
  fetch(`/api/public/area?district=${encodeURIComponent(d.district.id || "munhava")}`).then((r) => r.json())
    .then((a) => { LS.set(areaKey, a.buildings); if (S.map === m) draw(a.buildings); }).catch(() => {});
  const meDot = () => {
    m.svg.querySelector(".me-g")?.remove();
    if (!S.gps) return;
    const g = document.createElementNS("http://www.w3.org/2000/svg", "g");
    g.setAttribute("class", "me-g");
    const [x, y] = m.project(S.gps.lon, S.gps.lat);
    const c = document.createElementNS("http://www.w3.org/2000/svg", "circle");
    Object.entries({ cx: x, cy: y, r: 7 * m.metresPerPixel(), class: "me-dot" }).forEach(([k, v]) => c.setAttribute(k, v));
    g.appendChild(c);
    m.svg.appendChild(g);
  };
  m.onview = () => meDot();
  $("m-fit").onclick = fit;
  $("m-me").onclick = () => locate((ok) => { if (ok) { meDot(); m.fitTo(...m.project(S.gps.lon, S.gps.lat), 130); } else toast(L.gpsNo, false); });
  meDot();
}

function locate(cb) {
  if (!navigator.geolocation) return cb(false);
  navigator.geolocation.getCurrentPosition(
    (p) => { S.gps = { lat: p.coords.latitude, lon: p.coords.longitude, acc: Math.round(p.coords.accuracy), t: Date.now() }; cb(true); },
    () => cb(false), { enableHighAccuracy: true, timeout: 15000, maximumAge: 30000 });
}

// ---------- live GPS, direction arrow, compass, screen wake lock --------------------------------------
const ARROW = (px) => `<svg id="nav-arrow" class="pulse" width="${px}" height="${px}" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2l7 9h-4.5v11h-5V11H5z" fill="#E4570B"/></svg>`;

function startGps() {
  if (S.gpsWatch !== null || !navigator.geolocation || !window.isSecureContext) return;
  S.gpsWatch = navigator.geolocation.watchPosition(
    (p) => { S.gps = { lat: p.coords.latitude, lon: p.coords.longitude, acc: Math.round(p.coords.accuracy), t: Date.now() }; S.gpsErr = null; renderGps(); updateNav(); },
    (e) => { S.gpsErr = e.code || 1; renderGps(); },
    { enableHighAccuracy: true, maximumAge: 5000, timeout: 30000 });
}

function renderGps() {
  const el = $("f-gps");
  if (!el) return;
  el.classList.toggle("hidden", !S.signedIn);
  const g = tx("gps");
  let text, q = "";
  if (!navigator.geolocation || !window.isSecureContext) text = g.none;
  else if (S.gpsErr && !S.gps) text = g.off;
  else if (!S.gps) text = g.wait;
  else { q = S.gps.acc <= 20 ? "good" : S.gps.acc <= 50 ? "fair" : "rough"; text = `${g.acc(S.gps.acc)} · ${g[q]}`; }
  el.className = "gpsbar" + (S.signedIn ? "" : " hidden") + (q ? " q-" + q : "");
  $("f-gps-t").textContent = text;
  const w = $("f-wake");
  w.textContent = S.wakeLock ? tx("wakeOn") : tx("wakeBtn");
  w.setAttribute("aria-pressed", String(!!S.wakeLock));
  const c = $("f-compass");
  c.textContent = tx("compassBtn");
  c.classList.toggle("hidden", !(typeof window.DeviceOrientationEvent?.requestPermission === "function" && S.heading === null));
}

function updateNav() {
  const t = S.navTarget, txt = $("nav-text");
  if (!t || !txt || !S.today) return;
  S.lastNav = Date.now();
  const o = origin();
  const [d, brg] = distBearing(o.p, [t.lat, t.lon]);
  const mine = o.src === L.fromYou;
  const dir = L.dirs[Math.round(brg / 45) % 8];
  txt.textContent = mine ? (d <= 12 ? tx("atDoor") : `${tx("youAre", Math.round(d))} · ${dir}`) : `${Math.round(d)} m ${dir}`;
  $("nav-sub").textContent = mine ? tx("gps").acc(S.gps.acc) : L.from(o.src);
  const compass = mine && S.heading !== null;
  $("nav-arrow").style.transform = `rotate(${(compass ? brg - S.heading : brg).toFixed(0)}deg)`;
  $("nav-mode").textContent = compass ? tx("compassUp") : tx("northUp");
}

function onOrient(e) {
  let h = null;
  if (typeof e.webkitCompassHeading === "number") h = e.webkitCompassHeading;           // iPhone
  else if (e.absolute && typeof e.alpha === "number") h = (360 - e.alpha) % 360;      // Android
  if (h === null) return;
  const first = S.heading === null;
  S.heading = (h + ((screen.orientation && screen.orientation.angle) || 0)) % 360;
  if (first) renderGps();
  if (Date.now() - S.lastNav > 200) updateNav();
}
addEventListener("deviceorientationabsolute", onOrient);
addEventListener("deviceorientation", onOrient);

// quiet: a re-try the leader did not tap (page shown again, app opened): no message if it fails
async function setWake(on, quiet = false) {
  S.wakeWanted = on; LS.set("wake", on);
  if (!on) { try { await S.wakeLock?.release(); } catch { /* already released */ } S.wakeLock = null; return renderGps(); }
  if (!("wakeLock" in navigator)) { S.wakeWanted = false; LS.set("wake", false); if (!quiet) toast(tx("wakeNo"), false); return renderGps(); }
  try {
    S.wakeLock = await navigator.wakeLock.request("screen");
    S.wakeLock.addEventListener("release", () => { S.wakeLock = null; renderGps(); });
  } catch { S.wakeLock = null; if (!quiet) toast(tx("wakeNo"), false); }
  renderGps();
}
document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible" && S.wakeWanted && !S.wakeLock) setWake(true, true); });

function renderCase() {
  $("f-title").textContent = L.newcase;
  const mode = S.caseMode;
  const opts = allTargets().map((t) => `<option value="${t.building}"${t.building === S.caseBuilding ? " selected" : ""}>${esc(L.building(t.building))} · ${esc(t.ring)}</option>`).join("");
  const gpsLine = S.gps ? (S.gps.acc <= 50 ? L.gpsGot(S.gps.acc) : L.gpsBad(S.gps.acc)) : "";
  // No house is chosen for the leader: the first one on the list would be reported by mistake.
  const none = `<option value="">${esc(tx("pickHouse"))}</option>`;
  $("f-main").innerHTML = `<div class="screen"><p class="note synth-note">${esc(L.synth)}</p><div class="lbl">${esc(L.caseWhat)}</div>
    <textarea id="c-desc" maxlength="500" placeholder="${esc(L.casePh)}">${esc(S.caseDraft || "")}</textarea>
    <div class="lbl">${esc(L.caseWhere)}</div>
    <div class="seg"><button data-m="list" class="${mode === "list" ? "on" : ""}">${I.home}${esc(L.onList)}</button><button data-m="gps" class="${mode === "gps" ? "on" : ""}">${I.pin}${esc(L.myGps)}</button></div>
    <div style="margin-top:10px">${mode === "list" ? `<select id="c-b" aria-label="${esc(L.onList)}">${none}${opts}</select>` :
      `<button class="btn-x" id="c-gps" type="button">${I.pin}${esc(L.gpsGet)}</button><p class="note" id="c-gps-s">${esc(gpsLine)}</p>`}</div>
    <div class="lbl">${esc(L.placeWords)}</div><input type="text" id="c-place" maxlength="200" placeholder="${esc(L.place)}" value="${esc(S.casePlace || "")}">
    <button class="btn-x primary" id="c-send">${I.send}${esc(L.sendCase)}</button></div>`;
  // Every redraw (GPS found, list/GPS switch, the refresh each minute) keeps the place and the building.
  $("c-place").oninput = (e) => { S.casePlace = e.target.value; LS.set("casePlace", S.casePlace); };
  if ($("c-b")) $("c-b").onchange = (e) => { S.caseBuilding = +e.target.value || null; };
  $("c-desc").oninput = (e) => { S.caseDraft = e.target.value; LS.set("caseDraft", S.caseDraft); };
  $("f-main").querySelectorAll("[data-m]").forEach((b) => (b.onclick = () => { S.caseMode = b.dataset.m; renderCase(); }));
  if ($("c-gps")) $("c-gps").onclick = () => locate((ok) => { if (!ok) toast(L.gpsNo, false); renderCase(); });
  $("c-send").onclick = () => {
    const desc = $("c-desc").value.trim();
    if (desc.length < 3) return $("c-desc").focus();
    const c = { key: newKey("c"), description: desc, place: $("c-place").value.trim() || null };
    if (mode === "list" && $("c-b")?.value) c.building = +$("c-b").value;
    if (mode === "gps" && S.gps) Object.assign(c, { lat: S.gps.lat, lon: S.gps.lon, accuracy_m: S.gps.acc });
    if (!c.building && !c.place && c.lat === undefined) { toast(tx("needPlace"), false); return $("c-place").focus(); }
    change(() => S.cases.push(c)); LS.del("casePlace"); S.caseDraft = S.casePlace = ""; S.caseBuilding = null; LS.del("caseDraft");
    if (!navigator.onLine || !S.online) toast(L.caseQueued);
    go("today");
    flush();
  };
}

function renderHelp() {
  $("f-title").textContent = L.help;
  const bag = LS.get("bag", 0);
  $("f-main").innerHTML = `<div class="screen"><p class="note synth-note">${esc(L.synth)}</p>
    <textarea id="h-note" maxlength="300" placeholder="${esc(L.helpPh)}">${esc(S.helpNote || "")}</textarea>
    <button class="btn-x primary" id="h-send">${I.help}${esc(L.askHelp)}</button>
    <div class="lbl">${esc(L.officerSays)}</div>
    ${S.msgs.filter((m) => m.direction === "out").slice(0, 3).map((m) => `<div class="msgbox"><div class="from">${esc(m.party)} · ${esc(new Date(m.created_at).toLocaleString([], { hour: "2-digit", minute: "2-digit", day: "numeric", month: "short" }))}</div><p>${esc(m.body)}</p></div>`).join("") || `<p class="note">${esc(L.noMsg)}</p>`}
    <div class="lbl">${esc(L.bag)}</div>
    <div class="stepper"><button id="b-minus" aria-label="minus">−</button><b id="b-n">${bag}</b><button id="b-plus" aria-label="plus">+</button></div>
    <button class="btn-x dark" id="b-send">${I.send}${esc(L.sendBag)}</button><p class="note">${esc(L.bagNote)}</p>
    <div class="lbl">${esc(L.legend)}</div>
    <ul class="doors">${L.legendText.map(([k, txt]) => `<li style="cursor:default"><div><b>${esc(L.st[k])}</b><span class="m" style="font-family:var(--font-body);font-size:16px">${esc(txt)}</span></div><span class="chip ${k}">${I[k].replace(/width="\d+" height="\d+"/, 'width="18" height="18"')}</span></li>`).join("")}</ul>
    <button class="btn-x" id="h-out">${I.out}${esc(L.signout)}</button>
    <p class="note">${esc(S.today.team.name)} · ${esc(S.today.leader || "")} · ${esc(S.today.district.name)}${S.today.plan ? " · plan " + esc(S.today.plan.digest) : ""}</p></div>`;
  const setBag = (n) => { n = Math.max(0, Math.min(999, n)); LS.set("bag", n); $("b-n").textContent = n; };
  $("b-minus").onclick = () => setBag(LS.get("bag", 0) - 1);
  $("b-plus").onclick = () => setBag(LS.get("bag", 0) + 1);
  $("h-note").oninput = (e) => { S.helpNote = e.target.value; };
  $("h-send").onclick = () => { queueExtra({ help: true, note: $("h-note").value.trim() || null }); $("h-note").value = S.helpNote = ""; };
  $("b-send").onclick = () => queueExtra({ stock_left: LS.get("bag", 0) });
  $("h-out").onclick = async () => {
    reread(); // the other tab's reports count too
    const n = pendingVisits();
    if (n && !confirm(L.signoutWarn(n))) return;
    LS.set("logoutDue", true); // without signal the server is told as soon as there is one
    ["queue", "inflight", "extras", "cases", "caseDraft", "casePlace", "today", "msgs", "lastSent", "lastBuilding", "signedIn", "offlineSynced", "owner"].forEach(LS.del);
    Object.assign(S, { queue: [], inflight: null, extras: [], cases: [], caseDraft: "", casePlace: "", caseBuilding: null, helpNote: "", today: null, msgs: [], lastSent: null, signedIn: false, owner: null });
    logoutDue();
    render();
  };
}

// HELP and the bag count travel as their own small batch, after any visits waiting. Saved on the phone
// at the tap, like a visit, so a call for help survives no signal and a closed app.
function queueExtra(extra) {
  change(() => {
    if (extra.stock_left !== undefined) S.extras = S.extras.filter((x) => x.stock_left === undefined); // newest count wins
    if (!S.extras.some((x) => x.help && extra.help && x.note === extra.note)) S.extras.push(extra);
  });
  toast(navigator.onLine && S.online ? L.sync.sending : L.savedPhone);
  renderSync();
  flush();
}

let leaving = null; // one log-out request at a time
function logoutDue() {
  if (!LS.get("logoutDue", false) || S.signedIn) return leaving;
  return (leaving ||= fetch("/api/field/logout", { method: "POST" })
    .then((r) => { if (r.ok) LS.del("logoutDue"); }, () => {}) // no signal: the next try is in 15 s
    .finally(() => { leaving = null; }));
}

// ---------- boot -------------------------------------------------------------------------------------
document.querySelectorAll("[data-lang]").forEach((b) => (b.onclick = () => { L = T[b.dataset.lang]; LS.set("lang", b.dataset.lang); render(); }));
$("f-wake").onclick = () => setWake(!S.wakeLock);
$("f-compass").onclick = () => DeviceOrientationEvent.requestPermission().then((r) => { if (r !== "granted") toast(tx("gps").off, false); }).catch(() => {});
if (S.wakeWanted) setWake(true, true);
addEventListener("online", () => { S.online = true; logoutDue(); flush(); });
addEventListener("offline", () => { S.online = false; renderSync(); });
setInterval(() => { logoutDue(); reread(); if (pendingVisits()) flush(); }, 15000);
// another tab saved, sent, signed in or signed out
addEventListener("storage", (e) => {
  if (!e.key?.startsWith("rf.")) return;
  reread();
  const team = S.today?.team.id, was = S.signedIn;
  if (e.key === "rf.lastSent" || e.key === "rf.today") S.online = true; // the other tab reached the server
  if (e.key === "rf.lastSent") S.lastSent = LS.get("lastSent", null);
  if (e.key === "rf.today" || e.key === "rf.signedIn") { S.today = LS.get("today", null); S.signedIn = LS.get("signedIn", false); }
  if (S.signedIn !== was || S.today?.team.id !== team) render(); else renderSync();
});
setInterval(() => { if (document.visibilityState === "visible" && !pendingVisits() && S.signedIn) loadToday(); }, 60000);
if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch(() => {});

// A code can arrive in the link's #fragment (never sent to the server or written to logs). The link may
// also be opened while the app is already showing (same page, only the #fragment changes).
async function codeFromLink() {
  const m = location.hash.match(/code=([A-Za-z0-9-]{8,9})/);
  if (!m) return false;
  history.replaceState(null, "", location.pathname);
  await signIn(m[1]);
  return true;
}
addEventListener("hashchange", codeFromLink);

(async () => {
  if (await codeFromLink()) return;
  render();
  if (!S.signedIn) return; // never signed in on this phone: the form is showing, nothing to fetch yet
  await loadToday();
  flush();
})();
