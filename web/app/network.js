import { useState } from "react";
import Orbit from "./orbit";

const paths = {
  discover: "M18 10a8 8 0 1 1-16 0 8 8 0 0 1 16 0ZM16 16l6 6M7 10h6M10 7v6",
  optimize: "M3 6h10m4 0h4M3 12h4m4 0h10M3 18h10m4 0h4M13 4v4M7 10v4M17 16v4",
  pack: "m12 2 9 5v10l-9 5-9-5V7L12 2ZM3 7l9 5 9-5M12 12v10M7.5 4.5l9 5",
  check: "m5 12 4 4L19 6",
  verified: "m12 2 8 3v7c0 5-5 8-8 10-3-2-8-5-8-10V5l8-3ZM8 12l3 3 5-6",
  play: "M6 3v18l15-9Z",
  stop: "M4 4h16v16H4Z",
  key: "M12 7a5 5 0 1 1 5 5h-2l-3 3H9v3H6v3H3v-5l9-9ZM17 7h.1",
  pulse: "M1 12h5l4-9 4 18 4-9h5",
  down: "m6 9 6 6 6-6",
  profile: "M19 20v-2a4 4 0 0 0-4-4H9a4 4 0 0 0-4 4v2M16 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0Z",
};

export function Icon({ name, size = 18 }) {
  const solid = name === "play" || name === "stop";
  return <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true"
    fill={solid ? "currentColor" : "none"} stroke="currentColor" strokeWidth="1.7"
    strokeLinecap="round" strokeLinejoin="round"><path d={paths[name]} /></svg>;
}

export const titleFor = id => id.charAt(0).toUpperCase() + id.slice(1);

const roles = [
  { name: "Coordinator", skill: "discovery", icon: "discover", actions: ["intake", "discover"] },
  { name: "Optimizer", skill: "optimization", icon: "optimize", actions: ["accept_optimize", "catalog", "basket"] },
  { name: "Packer", skill: "packing", icon: "pack", actions: ["accept_pack", "slip"] },
];

const stages = [
  ["Discovery", "discover"], ["Optimization", "basket"], ["Packing", "accept_pack"], ["Verification", "slip"],
];

export function Progress({ run, events, label, detail }) {
  const finished = new Set(events.filter(e => e.decision === "accepted").map(e => e.action));
  const current = stages.findIndex(([, action]) => !finished.has(action));
  const owners = [events.find(e => e.action === "intake")?.actor, run?.assignments.optimizer,
    run?.assignments.packer, finished.has("accept_pack") && "verifier"];
  return <div className="progress">
    <div className="progress-label">
      <span className="mono">Task progress</span>
      <span className={"status " + (run?.state || "")} role="status">{label}</span>
    </div>
    <ol>{stages.map(([name, action], index) => {
      const done = finished.has(action);
      const ongoing = run && current === index && !["stopped", "failed", "done"].includes(run.state);
      return <li key={action} className={done ? "complete" : ongoing ? "current" : ""}
        aria-current={ongoing ? "step" : undefined}>
        <span>{done ? <Icon name="check" size={15} /> : index + 1}</span>
        <div>{name}{owners[index] && <small>{titleFor(owners[index])}</small>}</div>
      </li>;
    })}</ol>
    {detail}
  </div>;
}

export function useAgents(profiles, run, events, connected) {
  const [expanded, setExpanded] = useState(null);
  const changes = events.flatMap(event => event.evidence.scores ||
    (event.evidence.score ? [event.evidence.score] : []));
  const agents = profiles.map(agent => {
    const role = roles.find(r => agent.skills.includes(r.skill));
    const selected = agent.id === "mira" || Object.values(run?.assignments || {}).includes(agent.id);
    const active = connected && selected && role?.actions.includes(run?.state);
    return { ...agent, role, selected, active, scoreChange: changes.find(s => s.agent === agent.id) };
  }).sort((a, b) => roles.indexOf(a.role) - roles.indexOf(b.role));

  function selectProfile(id) {
    setExpanded(id);
    const button = document.getElementById("agent-" + id);
    button.focus({ preventScroll: true });
    button.scrollIntoView({ block: "center" });
  }

  const working = agents.find(agent => agent.active);
  const map = <div className="orbit-map" role="group" aria-label="Agent network">
    <Orbit active={!!working} />
    {run?.assignments.optimizer && <svg className="handoffs" aria-hidden="true" viewBox="0 0 744 446">
      <path className={working?.role === roles[1] ? "live" : ""} d="M110 135 Q51 352 347 405" />
      {run.result.basket && <path className={working?.role === roles[2] ? "live" : ""}
        d="M347 405 Q669 369 641 148" />}
    </svg>}
    {roles.map((role, index) => {
      const matches = agents.filter(agent => agent.role === role);
      const agent = matches.find(agent => agent.selected) || (matches.length === 1 && matches[0]);
      if (!agent) return null;
      return <button key={role.skill} type="button"
        className={"node node-" + index + (agent.active ? " transmitting" : "")}
        aria-label={"Inspect " + titleFor(agent.id) + " profile"}
        onClick={() => selectProfile(agent.id)}>
        <i aria-hidden="true" />
        <span><b>{titleFor(agent.id)}</b><small>{agent.active ? "Working…" : role.name}</small></span>
      </button>;
    })}
  </div>;

  const directory = <section id="agents" aria-labelledby="directory-heading">
    <div className="section-heading">
      <h2 id="directory-heading">Agent directory</h2>
      {!agents.length && <span className="mono">{connected ? "No profiles" : "Waiting for profiles"}</span>}
    </div>
    <div className="agents">
      {agents.map(agent => {
        const open = expanded === agent.id;
        const id = "permissions-" + agent.id;
        const delta = agent.scoreChange?.delta;
        return <article key={agent.id} className={"agent " + agent.role?.skill + (agent.active ? " active" : "")}>
          <button id={"agent-" + agent.id} className="agent-toggle" aria-expanded={open}
            aria-controls={id} onClick={() => setExpanded(open ? null : agent.id)}>
            <span className="role-icon"><Icon name={agent.role?.icon || "profile"} size={22} /></span>
            <span className="identity"><strong role="heading" aria-level="3">{titleFor(agent.id)}</strong>
              <small>{agent.owner}</small></span>
            <span className="score">
              <strong>{agent.score}{!!delta && <em className={delta < 0 ? "loss" : ""}>{delta > 0 && "+"}{delta}</em>}</strong>
              <small>Reputation</small>
            </span>
            <span className="skill">{agent.skills.join(" · ")}</span>
            <span className="permission-link">Permissions <Icon name="down" size={14} /></span>
          </button>
          <div className="agent-info" id={id} hidden={!open}>
            <p className="mono">Allowed actions</p>
            <p>{agent.permissions.map(p => p.replaceAll("_", " ")).join(", ")}</p>
            <p className="mono">Key fingerprint</p>
            <code>{agent.fingerprint}</code>
          </div>
        </article>;
      })}
    </div>
  </section>;
  return { map, directory };
}
