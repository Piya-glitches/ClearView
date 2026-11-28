import { useState } from 'react'
import { OPERATIONS, ALERT, FEED, STATS, SIGNALS, FLOW, RECORDS, ASK_PROMPTS } from './data.js'
import Logo from './Logo.jsx'

const P = {
  Today: 'M12 3v2M12 19v2M4.2 4.2l1.4 1.4M18.4 18.4l1.4 1.4M3 12h2M19 12h2M4.2 19.8l1.4-1.4M18.4 5.6l1.4-1.4M12 8a4 4 0 100 8 4 4 0 000-8z',
  Operations: 'M4 5h7v7H4zM13 5h7v7h-7zM4 14h7v5H4zM13 14h7v5h-7z',
  'Ask ClearView': 'M4 5h16v11H9l-5 4z',
  Decisions: 'M5 12.5l4.5 4.5L19 7.5',
  Records: 'M6 3h9l4 4v14H6zM14 3v5h5',
}
const NAV = Object.keys(P).map((k) => [k, k])
const Icon = ({ n }) => <svg className="ic" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden><path d={P[n]} /></svg>

export default function Dashboard({ profile, onReset }) {
  const [tab, setTab] = useState('Today')
  const [log, setLog] = useState([])
  const [toast, setToast] = useState('')
  const say = (t) => { setToast(t); setTimeout(() => setToast(''), 2600) }
  const initials = (profile.name || 'U').slice(0, 1).toUpperCase()
  return (
    <div className="app">
      <aside className="side">
        <Logo />
        <nav>{NAV.map(([n, ic]) => (
          <button key={n} className={tab === n ? 'on' : ''} onClick={() => setTab(n)}><Icon n={ic} />{n}{n === 'Today' && !log.length && <i className="dot" />}</button>
        ))}</nav>
        <div className="foot"><div className="biz"><b>{profile.business}</b><span>{profile.sector} · {profile.place}</span></div><button className="link" onClick={onReset}>Restart setup</button></div>
      </aside>
      <div className="col">
        <header className="bar">
          <span className="date">{new Date().toLocaleDateString('en-IN', { weekday: 'long', day: 'numeric', month: 'long' })}</span>
          <span className="pill ok">● Feed updated · {FEED.version}</span>
          <span className="avatar" title={profile.name}>{initials}</span>
        </header>
        <main className="main">
          {tab === 'Today' && <Today profile={profile} log={log} setLog={setLog} say={say} go={setTab} />}
          {tab === 'Operations' && <Operations />}
          {tab === 'Ask ClearView' && <Ask />}
          {tab === 'Decisions' && <Decisions log={log} />}
          {tab === 'Records' && <Records say={say} />}
        </main>
      </div>
      {toast && <div className="toast" role="status">{toast}</div>}
    </div>
  )
}

function Today({ profile, log, setLog, say, go }) {
  const [open, setOpen] = useState(false)
  const [pick, setPick] = useState(ALERT.options[0].id)
  const [reason, setReason] = useState('')
  const done = log.find((l) => l.alert === ALERT.title)
  const act = (action) => { setLog((p) => [...p, { alert: ALERT.title, action, choice: ALERT.options.find((o) => o.id === pick).name, reason, at: new Date().toLocaleString('en-IN') }]); say(`${action}. Saved to Decisions.`) }
  return (
    <>
      <h1 className="ink">Good morning, {profile.name}.</h1>
      <p className="lede">{done ? 'Nothing else needs you right now.' : 'One thing needs your attention today.'}</p>
      <div className="stats">{STATS.map((s) => <div key={s.label} className={'stat ' + s.tone}><span>{s.label}</span><b>{s.value}</b></div>)}</div>
      <div className="grid">
        <div>
          {done ? (
            <div className="card calm"><b>{done.action}.</b> {done.choice}<p className="hint">ClearView will check how this turned out at the next data refresh.</p><button className="link" onClick={() => go('Decisions')}>View in Decisions</button></div>
          ) : (
            <article className="card">
              <p className="tag">{ALERT.level}</p>
              <h2>{ALERT.title}</h2>
              <h3>What is happening</h3><ul>{ALERT.happening.map((t) => <li key={t}>{t}</li>)}</ul>
              <h3>What it means for you</h3><ul>{ALERT.means.map((t) => <li key={t}>{t}</li>)}</ul>
              <button className="link" onClick={() => setOpen(!open)}>{open ? 'Hide' : 'Show'} how sure we are</button>
              {open && <ul className="evidence">{ALERT.evidence.map(([a, b]) => <li key={a}><span>{a}</span><em>{b}</em></li>)}</ul>}
              <h3>Your options</h3>
              <div className="opts">{ALERT.options.map((o) => (
                <label key={o.id} className={'opt' + (pick === o.id ? ' on' : '')}>
                  <input type="radio" name="opt" checked={pick === o.id} onChange={() => setPick(o.id)} />
                  <span><b>{o.name}</b>{o.pick && <small> Suggested</small>}<br />{o.note}</span>
                </label>))}</div>
              <input className="box small" placeholder="Why this choice? (optional, helps ClearView learn)" value={reason} onChange={(e) => setReason(e.target.value)} />
              <div className="row">
                <button className="next" onClick={() => act('Accepted')}>Accept</button>
                <button className="ghost" onClick={() => act('Modified')}>Modify</button>
                <button className="ghost" onClick={() => act('Deferred')}>Decide later</button>
                <button className="ghost" onClick={() => act('Rejected')}>Reject</button>
              </div>
            </article>
          )}
        </div>
        <div className="rail">
          <section className="card slim"><h3>Worth knowing</h3>
            {SIGNALS.map((s) => <div className="sig" key={s.title}><span className={'pill ' + s.tone}>{s.tag}</span><b>{s.title}</b><p>{s.note}</p></div>)}
          </section>
          <section className="card slim"><h3>Where information comes from</h3>
            <p className="hint tight">{FEED.mode} · {FEED.sources} sources checked. Nothing about your business leaves this computer.</p>
          </section>
        </div>
      </div>
    </>
  )
}

function Operations() {
  const [sub, setSub] = useState('Supply chain')
  const d = OPERATIONS[sub]
  return (
    <>
      <h1 className="ink">Operations</h1>
      <p className="lede">How your business runs, from suppliers to customers. Pick a stage to look closer.</p>
      <div className="flow">{FLOW.map((f, i) => (
        <button key={f.key} className={'stage' + (sub === f.key ? ' on' : '')} onClick={() => setSub(f.key)}>
          <i className={'sd ' + f.state} /><b>{f.key}</b><span>{f.count}</span>{i < FLOW.length - 1 && <em aria-hidden>›</em>}
        </button>))}</div>
      <p className="lede mid">{d.summary}</p>
      <div className="card flush"><table>
        <thead><tr>{d.columns.map((c) => <th key={c}>{c}</th>)}</tr></thead>
        <tbody>{d.rows.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j}>{/risk/i.test(c) ? <span className="pill amber">{c}</span> : c === 'Normal' ? <span className="pill ok">{c}</span> : c}</td>)}</tr>)}</tbody>
      </table></div>
    </>
  )
}

function Ask() {
  const [msgs, setMsgs] = useState([{ me: false, t: 'Ask me anything about your business, or tell me something new.' }])
  const [t, setT] = useState('')
  const [mic, setMic] = useState(false)
  const send = (q) => {
    const text = (q ?? t).trim(); if (!text) return
    setMsgs((m) => [...m, { me: true, t: text }, { me: false, t: ASK_PROMPTS[text] || 'This is a demo reply. Once the local model is connected, ClearView will answer from your records.' }]); setT('')
  }
  return (
    <>
      <h1 className="ink">Ask ClearView</h1>
      <div className="card chat">{msgs.map((m, i) => <p key={i} className={m.me ? 'me' : 'bot'}>{m.t}</p>)}</div>
      <div className="chips tight">{Object.keys(ASK_PROMPTS).map((q) => <button key={q} className="chip sm" onClick={() => send(q)}>{q}</button>)}</div>
      <div className="row">
        <input className="box" value={t} placeholder={mic ? 'Listening…' : 'Type your question'} onChange={(e) => setT(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && send()} />
        <button className={'ghost' + (mic ? ' live' : '')} onClick={() => setMic(!mic)}>{mic ? 'Stop' : 'Speak'}</button>
        <button className="next" onClick={() => send()}>Send</button>
      </div>
    </>
  )
}

function Decisions({ log }) {
  return (
    <>
      <h1 className="ink">Decisions</h1>
      <p className="lede">Every recommendation you respond to, so ClearView can learn what works for you.</p>
      {log.length === 0 ? <div className="card empty"><b>No decisions yet</b><p>Respond to a recommendation on Today and it will appear here.</p></div>
        : log.map((l, i) => <div className="card" key={i}><span className="pill ok">{l.action}</span> <b>{l.choice}</b><p className="hint">{l.alert}. {l.reason && `Your reason: ${l.reason}. `}{l.at}</p></div>)}
    </>
  )
}

function Records({ say }) {
  const [rows, setRows] = useState(RECORDS)
  const up = (key, f) => { if (!f) return; setRows((r) => r.map((x) => x.key === key ? { ...x, file: f.name, state: 'Needs review' } : x)); say(`${f.name} uploaded. Review the column mapping before importing.`) }
  return (
    <>
      <h1 className="ink">Records</h1>
      <p className="lede">The more ClearView knows, the better its advice. Files are checked before anything is saved.</p>
      <div className="card flush">{rows.map((r) => (
        <div className="rec" key={r.key}>
          <div><b>{r.key}</b><span>{r.file || 'Nothing uploaded'}</span></div>
          <span className={'pill ' + (r.state === 'Imported' ? 'ok' : r.state === 'Missing' ? 'grey' : 'amber')}>{r.state}</span>
          <label className="ghost sm">{r.file ? 'Replace' : 'Upload'}<input type="file" hidden onChange={(e) => up(r.key, e.target.files[0])} /></label>
        </div>))}</div>
    </>
  )
}
