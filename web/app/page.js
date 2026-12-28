"use client";

import { useEffect, useRef, useState } from "react";
import { Icon, Progress, titleFor, useAgents } from "./network";
import Security from "./security";

const API = "http://127.0.0.1:8000";
const FINAL_STATES = ["done", "failed", "stopped"];
const ACTIONS = {
  create: "Run created", intake: "Brief confirmed", discover: "Partners selected",
  accept_optimize: "Optimizer assigned", model: "Request analysis", catalog: "Catalog verification",
  basket: "Basket verification", accept_pack: "Packer assigned", slip: "Receipt verification",
  stop: "Operator stop",
};
const PHASES = {
  intake: "Checking request", discover: "Finding agents", accept_optimize: "Assigning search",
  catalog: "Reading your list and searching…", basket: "Comparing prices",
  accept_pack: "Assigning packing", slip: "Checking stock", done: "Verified",
  stopped: "Stopped", failed: "Failed",
};
const currency = (paise) => "₹" + (paise / 100).toFixed(2);

function failureText(reason = "") {
  if (reason.startsWith("Local LLM failed.")) {
    if (reason.includes("unavailable") || reason.includes("start llama-cli"))
      return "Local model unavailable. Check the llama.cpp and Qwen paths.";
    if (reason.includes("timeout") || reason.includes("exited"))
      return "Qwen did not finish. Try again.";
    return "Qwen could not read the list. Try one quantity and product per line.";
  }
  if (reason.startsWith("Marketplace unavailable")) return "Marketplace offline. Start the service on port 8001.";
  if (reason.startsWith("No marketplace matches")) return reason + " Try another school supply.";
  const budget = reason.match(/costs (\d+) paise\. Budget is (\d+) paise/);
  if (budget) return `The cheapest basket costs ${currency(budget[1])}. Your limit is ${currency(budget[2])}.`;
  return reason || "No receipt issued. Check run activity.";
}

async function readApi(path, options) {
  const response = await fetch(API + path, { cache: "no-store", ...options });
  if (!response.ok) {
    if (response.status === 403) throw new Error("Check your operator token and try again.");
    const body = await response.json();
    throw new Error(typeof body.detail === "string" ? body.detail : "Request failed.");
  }
  return response.json();
}

function ScoreChange({ score }) {
  return <span className="score-change">
    {titleFor(score.agent)} {score.before} → {score.after}
    {score.already_recorded && " · Already awarded"}
  </span>;
}

function Evidence({ event }) {
  const data = event.evidence;
  return <>
    {data.candidates && (
      <details className="candidate-list" open>
        <summary>Discovery candidates</summary>
        <ul>{data.candidates.map((candidate, index) => (
          <li key={index}><strong>{titleFor(candidate.agent)}</strong>
            {" · "}{candidate.role}{" · "}{candidate.reason}</li>
        ))}</ul>
      </details>
    )}
    {data.single_turn && <p className="event-note">
      {data.model} · {data.seconds}s · exit {data.exit_code}
    </p>}
    {data.mode === "mock" && event.action === "model" && <p className="event-note">Mock parser</p>}
    {data.searches && event.action === "catalog" && data.searches.map(item =>
      <p className="event-note" key={item.term}>
        {item.term}{item.term !== item.query ? " → " + item.query : ""} · {item.matches} offers
        {item.correction_reason && " · " + item.correction_reason}
      </p>)}
    {(data.scores || (data.score ? [data.score] : [])).map((score) => (
      <ScoreChange key={score.agent} score={score} />
    ))}
  </>;
}

function Audit({ events }) {
  return <section className="panel activity" aria-labelledby="audit-title">
    <div className="panel-heading">
      <h2 id="audit-title"><Icon name="pulse" />Run activity</h2>
      <span className="mono">{events.length} events</span>
    </div>
    {!events.length ? <p className="empty">Start a run to see agent decisions and handoffs.</p> :
      <ol className="audit-list">
        {[...events].reverse().map(event => {
          const rejected = ["failed", "rejected"].includes(event.decision);
          return <li key={event.id} className={rejected ? "rejection" : ""}>
            <div className="log-head">
              <span className="actor">{titleFor(event.actor)}</span>
              <span className="decision">{event.decision}</span>
              <time dateTime={event.time}>{new Date(event.time).toLocaleTimeString("en-GB")}</time>
            </div>
            <h3>{ACTIONS[event.action] || event.action}</h3>
            <p>{rejected ? failureText(event.reason) : event.reason}</p>
            <Evidence event={event} />
          </li>;
        })}
      </ol>}
  </section>;
}

function MarketplaceResult({ run }) {
  const { basket, slip, marketplace } = run?.result || {};
  const verified = run?.state === "done";
  return <section className="panel receipt" aria-labelledby="receipt-title">
    <div className="panel-heading"><h2 id="receipt-title"><Icon name="pack" />Shopping receipt</h2>
      {verified && <span className="status done">Verified</span>}</div>
    {verified ? <>
      <div className="basket-summary">
        <div><span className="quiet">Lowest total</span><p>{currency(basket.paise)}</p></div>
        {marketplace.cap !== null &&
          <span className="basket-ids">Budget {currency(marketplace.cap)}</span>}
      </div>
      <div className="offer-scroll"><table>
        <thead><tr><th>Product</th><th>Packs × price</th><th>Units</th><th>Total</th></tr></thead>
        <tbody>{basket.lines.map(line => <tr key={line.id}>
          <td>{line.name.split(" · ")[0]}<small>{line.id}</small></td>
          <td>{line.packs} × {currency(line.paise / line.packs)}</td><td>{line.units}</td><td>{currency(line.paise)}</td>
        </tr>)}</tbody>
      </table></div>
      <div className="quotes">
        <ul>{slip.map(row =>
          <li key={row.query}>{row.query} · {row.requested} requested, {row.supplied} supplied</li>)}</ul>
        <p className="quiet">Price and stock checked against the local marketplace.</p>
      </div>
    </> : <p className="empty">{run?.state === "failed" ? "No receipt issued. See the decision in run activity."
        : run?.state === "stopped" ? "Stopped before verification. No points awarded."
        : run ? "Waiting for price and stock checks…" : "Your verified basket will appear here."}</p>}
    {marketplace && <details className="quotes" open>
      <summary>Marketplace search results</summary>
      {marketplace.items.map(item => <div className="offer-group" key={item.term}>
        <h3>{item.term === item.query ? item.query : item.term + " → " + item.query}</h3>
        <p className="quiet">Requested quantity · {item.quantity}</p>
        <div className="offer-scroll"><table>
          <thead><tr><th>Product</th><th>Units</th><th>Stock</th><th>Price</th></tr></thead>
          <tbody>{Object.values(item.products).map(product => <tr key={product.id}>
            <td>{product.name.split(" · ")[0]}<small>{product.id}</small></td>
            <td>{product.pack_quantity}/pack</td><td>{product.stock} packs</td><td>{currency(product.paise)}</td>
          </tr>)}</tbody>
        </table></div>
      </div>)}
    </details>}
    {run && <details className="quotes"><summary>Original requirements</summary>
      <pre>{run.input.requirements}</pre></details>}
  </section>;
}

export default function Dashboard() {
  const [profiles, setProfiles] = useState([]);
  const [run, setRun] = useState(null);
  const [events, setEvents] = useState([]);
  const [token, setToken] = useState("");
  const [requirements, setRequirements] = useState("");
  const [sending, setSending] = useState("");
  const [error, setError] = useState("");
  const [offline, setOffline] = useState(null);
  const [help, setHelp] = useState(false);
  const [section, setSection] = useState("network");
  const version = useRef(0);
  const active = !!run && !FINAL_STATES.includes(run.state);
  const shoppingRun = run?.input.requirements ? run : null;
  const shoppingEvents = shoppingRun ? events : [];
  const { map, directory } = useAgents(profiles, shoppingRun, shoppingEvents, offline === false);
  const runLabel = offline ? "Disconnected" : offline === null ? "Connecting…" :
    sending === "start" ? "Starting…" : sending === "stop" ? "Stopping…" :
    PHASES[shoppingRun?.state] || "Ready";
  const failed = shoppingRun?.state === "failed";
  const failure = failed && events.findLast(event => ["failed", "rejected"].includes(event.decision));

  useEffect(() => {
    let mounted = true;
    let timer;
    function trackSection() {
      const sections = ["network", "agents", "activity", "security"];
      const bottom = window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 2;
      setSection(bottom ? "security" : sections.filter(id =>
        document.getElementById(id)?.getBoundingClientRect().top <= 120).at(-1) || "network");
    }
    trackSection();
    window.addEventListener("scroll", trackSection, { passive: true });
    async function poll() {
      const revision = version.current;
      let delay = 2500;
      try {
        const [agents, latest] = await Promise.all([readApi("/agents"), readApi("/runs/latest")]);
        const activity = latest ? await readApi("/runs/" + latest.id + "/events?after=0") : [];
        if (mounted && revision === version.current) {
          if (latest && !FINAL_STATES.includes(latest.state)) delay = 450;
          setProfiles(agents);
          setRun(latest);
          setEvents(activity);
          setOffline(false);
        }
      } catch {
        if (mounted && revision === version.current) setOffline(true);
      } finally {
        if (mounted) timer = setTimeout(poll, delay);
      }
    }
    poll();
    return () => { mounted = false; clearTimeout(timer); window.removeEventListener("scroll", trackSection); };
  }, [active]);

  async function act(operation) {
    setSending(operation);
    version.current++;
    setError("");
    try {
      const headers = { "X-Operator-Token": token.trim(), "Content-Type": "application/json" };
      if (operation === "start") {
        const request = { mode: "local", fixture: "marketplace", requirements: requirements.trim() };
        const started = await readApi("/runs", { method: "POST", headers, body: JSON.stringify(request) });
        const latest = await readApi("/runs/" + started.id);
        version.current++;
        setRun(latest);
        setEvents([]);
      } else {
        const stopped = await readApi("/runs/" + run.id + "/stop", { method: "POST", headers });
        version.current++;
        setRun(stopped);
      }
    } catch (problem) {
      setError(problem instanceof TypeError ? "Cannot reach KitProof. Check the backend." : problem.message);
    } finally {
      setSending("");
    }
  }

  const stopDisabled = !active || !token.trim() || !!sending;
  return <>
    <header className="mast">
      <div className="wrap bar">
        <a className="brand" href="#network" aria-label="KitProof home">
          <i aria-hidden="true" />KitProof
        </a>
        <nav aria-label="Dashboard">
          {["network", "agents", "activity", "security"].map(id =>
            <a key={id} href={"#" + id} aria-current={section === id ? "location" : undefined}>
              {titleFor(id)}</a>)}
        </nav>
        <span className={"connection " + (offline === false ? "online" : "")}>
          {offline === null ? "Connecting" : offline ? "Offline" : "Connected"}
        </span>
        {active && <button className="stop compact" disabled={stopDisabled} onClick={() => act("stop")}
          aria-label="Emergency stop"><Icon name="stop" size={12} />Stop</button>}
      </div>
    </header>
    <main className="wrap">
      <section id="network" className="hero" aria-labelledby="job-title">
        <div className="intro">
          <div className="kicker">Local agent network</div>
          <h1 id="job-title">School supplies<span>.</span></h1>
          <p>List what you need and set an optional budget. Your agents find the lowest price and verify stock.</p>
        </div>
        {map}
        <div className="controls">
          <div className="shopping">
            <label htmlFor="requirements">Shopping list</label>
            <textarea id="requirements" maxLength={600} rows={2} value={requirements} disabled={active}
              onChange={e => { setRequirements(e.target.value); setError(""); }}
              placeholder="4 notebooks and 6 pens under ₹150" />
          </div>
          <div>
            <div className="token-label">
              <label htmlFor="operator-token">Operator token</label>
              <button className="help" aria-label="Show token instructions" aria-expanded={help}
                onClick={() => setHelp(!help)}>?</button>
            </div>
            <div className="secret">
              <Icon name="key" size={16} />
              <input id="operator-token" type="password" value={token}
                onChange={e => { setToken(e.target.value); setError(""); }}
                placeholder="Paste your token" autoComplete="off" spellCheck={false} />
            </div>
            {help && <p className="hint">In the project terminal, run <code>python -m kit operator-token</code>.</p>}
          </div>
          <div className="buttons">
            <button className="start" disabled={offline !== false || !token.trim() || active || !!sending ||
              !requirements.trim()}
              onClick={() => act("start")}><Icon name="play" size={14} />{active ? "Running…" : sending === "start" ? "Starting…" : "Start run"}</button>
            <button className="stop" disabled={stopDisabled} onClick={() => act("stop")}>
              <Icon name="stop" size={13} />{sending === "stop" ? "Stopping…" : "Stop run"}</button>
          </div>
          {(error || offline) && <p className="problem" role="alert">
            {error || "KitProof is offline. Start the backend on port 8000."}</p>}
        </div>
      </section>
      <Progress label={runLabel} run={shoppingRun} events={shoppingEvents} detail={
        !offline && !sending && (failed ? <p role="alert">{failureText(failure?.reason)}</p> :
          shoppingRun?.state === "done" ? <a href="#activity">View receipt · {currency(run.result.basket.paise)} ↓</a> :
          shoppingRun?.state === "stopped" ? <p>Agent writes blocked. No points awarded.</p> : null)
      } />
      {directory}
      <div id="activity" className="evidence-grid">
        <Audit events={shoppingEvents} />
        <MarketplaceResult run={shoppingRun} />
      </div>
      <Security />
    </main>
  </>;
}
