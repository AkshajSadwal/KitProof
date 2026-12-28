import report from "./checks.json";
import { Icon, titleFor } from "./network";

const titles = {
  impersonation: "Impersonation & replay",
  reviews: "Colluding reviews",
  "bad-work": "Invalid work",
};

// Show one row per distinct attempt. Keep repeated reviews and retries in the transcript.
function decisions(lines) {
  const rows = [];
  const reviewKinds = new Set();
  for (const [index, line] of lines.entries()) {
    if (!line.startsWith("Tried: ")) continue;
    const attempt = line.slice(7).split(" {")[0];
    const response = lines[index + 1].split(" {")[0];
    const [verdict, reason] = response.split(": ");
    if (!reason || attempt === "exact replay" || attempt === "same claim with a fresh signature") continue;
    if (reason.includes("zero reputation weight")) {
      const kind = attempt.includes("gives colluder-") ? "mutual" : "promotion";
      if (reviewKinds.has(kind)) continue;
      reviewKinds.add(kind);
    }
    rows.push({ attempt, verdict, reason });
  }
  return rows;
}

function Attack({ name, check }) {
  const lines = check.output;
  const scores = [...new Set(lines.filter(line => line.startsWith("Reputation ")))];
  const penalty = scores.filter(line => {
    const [, , before, , after] = line.split(" ");
    return Number(after) < Number(before);
  });
  const changes = name === "impersonation" ? scores : penalty.length ? penalty : scores.slice(0, 2);
  const cases = lines.filter(line => line.startsWith("One penalty.")).length;
  const reviews = lines.filter(line => line.includes("zero reputation weight")).length;
  const summary = cases ? cases + " invalid submissions rejected · valid control accepted"
    : reviews ? reviews + " signed reviews · zero score weight"
    : lines.filter(line => line.startsWith("rejected:")).length + " attempts rejected · genuine response accepted once";

  return <details className="attack">
    <summary>
      <span className="outcome"><Icon name="verified" size={17} />{lines.at(-1)}</span>
      <span className="case-title">{titles[name]}<small>{summary}</small></span>
      <span className="deltas">{changes.map(line => {
        const [, agent, before, , after] = line.split(" ");
        return <span key={line}>{titleFor(agent.slice(0, -1))} {before} → {after}</span>;
      })}</span>
      <Icon name="down" size={16} />
    </summary>
    <div className="report">
      <code>{check.command}</code>
      <table aria-label={titles[name] + " decisions"}>
        <tbody>{decisions(lines).map(row => <tr key={row.attempt}>
          <td>{row.attempt}</td>
          <td><span className={"verdict " + row.verdict}>{row.verdict}</span></td>
          <td>{row.reason}</td>
        </tr>)}</tbody>
      </table>
      <details>
        <summary>Full command output</summary>
        <pre tabIndex={0} aria-label={titles[name] + " command output"}>{lines.join("\n")}</pre>
      </details>
    </div>
  </details>;
}

export default function Security() {
  return <section id="security" aria-labelledby="security-heading">
    <div className="section-heading">
      <h2 id="security-heading">Security checks</h2>
      <span className="mono">Recorded · {report.captured.slice(0, 10)} UTC</span>
    </div>
    <p>Captured from isolated CLI runs. Scores are separate from the shopping ledger.</p>
    <div className="panel">
      {Object.entries(report.checks).map(([name, check]) => <Attack key={name} name={name} check={check} />)}
    </div>
  </section>;
}
