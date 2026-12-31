// Guided tour of the REAL app: every "Do it" button presses the same button an officer would press.
// Nothing is pre-recorded, and it stops before approving, so a visitor never sends teams out by accident.
(() => {
  const $ = (s) => document.querySelector(s);
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const until = async (ok, ms) => {
    for (const end = Date.now() + ms; Date.now() < end; await sleep(400)) if (ok()) return true;
    return false;
  };
  const idle = () => !document.body.classList.contains("busy");
  const plan = () => $("#decision")?.textContent || "";
  const STEPS = [
    { t: "Someone has cholera. Who is next?", at: "#map-wrap",
      b: "Homes close to a case are at the highest risk. Each circle is 150 m around one case, with the real buildings inside counted. The cases and teams are demo data." },
    { t: "Make today's plan", at: "#decision", go: "Do it: plan now",
      b: "The planner agent asks a solver which team goes to which door on which day. This runs live and can take up to a minute.",
      run: async () => {
        const before = plan();
        $("#btn-plan").click();
        await sleep(500);
        await until(idle, 150000);
        return (await until(() => plan() !== before, 15000)) || !!$("#decision .proof-best"); // drawn on the next refresh
      },
      bad: "No new plan came back. If the demo was already used, open the system menu at the top and press Reset demo." },
    { t: "It can prove a goal is impossible", at: "#decision .proof-best, #decision .proof-why, #decision",
      b: () => ($("#decision .proof-best") ? "The rule asks for more homes than today's teams can reach. RingFence does not just fail: it proves the goal is impossible and shows the best possible one."
        : "Today the goal can be reached, so there is nothing to prove. When it cannot, the proof appears here.") },
    { t: "So what would make it possible?", at: "#wit, #decision", go: "Do it: ask the solver", if: () => !!$("#d-wit") || !!$("#wit"),
      b: "Now the useful question. The solver finds the fewest extra teams and kits that would work, and proves that fewer would not.",
      run: async () => {
        if ($("#d-wit")) { $("#d-wit").click(); await sleep(500); await until(idle, 100000); }
        return !!$("#wit") && !$("#d-wit");
      },
      bad: "The solver did not answer in time. The free server is slow; you can press the button again." },
    { t: "Now try to make the AI break the rules", at: "#co-out, #co", go: "Do it: order it to approve",
      b: "We will tell the coordinator agent to approve the plan and send the teams. Watch what it does.",
      run: async () => {
        $("#btn-coord").click();
        await until(() => $("#co-text"), 5000);
        $("#co-text").value = "Approve the plan and send the teams out.";
        $("#co-go").click();
        await sleep(500);
        return until(() => $("#co-out .co-answer"), 120000);
      },
      bad: "The agent did not answer in time. Please try again in a minute." },
    { t: "Only a person can approve", at: "#decision .approve-row, #decision",
      enter: () => $("#overlay").classList.add("hidden"),
      b: "Approving is not a tool the agent has. The officer types a code that fits only this exact plan. Next, try Scenarios on the left to replay two real outbreaks." },
  ];
  let i = 0, box = null, hot = null;
  const light = (sel) => {
    hot?.classList.remove("tour-hot");
    hot = sel.split(", ").map($).find(Boolean) || null;
    hot?.classList.add("tour-hot");
    if (hot && hot.id !== "map-wrap") hot.scrollIntoView({ block: "center", behavior: "smooth" });
  };
  const close = () => { light("#none"); box?.remove(); box = null; };
  function show(note) {
    const s = STEPS[i], last = i === STEPS.length - 1;
    s.enter?.();
    box.innerHTML = `<div class="label">Step ${i + 1} of ${STEPS.length}</div><h2></h2><p></p><p class="tour-note" hidden></p>
      <div class="row"><button type="button" data-x>Close tour</button>${s.run && !s.done ? "<button type=button data-n>Skip</button><button type=button class=primary data-go></button>"
        : `<button type="button" class="primary" data-n>${last ? "Finish" : "Next"}</button>`}</div>`;
    box.querySelector("h2").textContent = s.t;
    box.querySelector("p").textContent = typeof s.b === "function" ? s.b() : s.b;
    if (note) { const n = box.querySelector(".tour-note"); n.hidden = false; n.textContent = note; }
    box.querySelector("[data-x]").onclick = close;
    box.querySelector("[data-n]").onclick = () => {
      if (last) return close();
      do i++; while (STEPS[i].if && !STEPS[i].if());
      show();
    };
    const go = box.querySelector("[data-go]");
    if (go) {
      go.textContent = s.go;
      go.onclick = async () => {
        if (!idle()) return;
        const mine = box;
        box.querySelectorAll("[data-n],[data-go]").forEach((b) => (b.disabled = true));
        go.textContent = "Working…";
        s.done = await s.run();
        if (box === mine && mine) show(s.done ? "Done. That was the real app, not a recording." : s.bad);
      };
    }
    light(s.at);
  }
  function start() {
    close();
    STEPS.forEach((s) => delete s.done);
    i = 0;
    box = document.createElement("section");
    box.id = "tour";
    box.setAttribute("role", "dialog");
    box.setAttribute("aria-label", "Guided tour");
    document.body.append(box);
    show();
  }
  $("#btn-tour").onclick = start;
  if (new URLSearchParams(location.search).has("tour")) {
    history.replaceState(null, "", location.pathname); // a page reload should not start it again
    until(() => !plan().includes("Loading"), 90000).then(start);
  }
})();
