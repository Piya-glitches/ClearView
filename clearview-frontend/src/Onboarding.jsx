import { useState, useEffect, useRef } from 'react'
import { SECTORS, LANGS } from './data.js'
import Logo from './Logo.jsx'

const STEPS = [
  { key: 'lang', q: () => 'Hello! Welcome! Namaste! Which language do you prefer?', why: 'You can switch any time. You can also speak instead of typing later.', type: 'options', options: LANGS },
 { key: 'name', q: () => 'What should I call you?', why: 'Just a first name is fine.', type: 'text', ph: 'Your name' },
{ key: 'email', q: () => 'What is your email address?', why: 'This identifies your ClearView workspace.', type: 'text', ph: 'you@example.com' },
{ key: 'business', q: (a) => `Hey ${a.name}! What is the name of your business?`, why: 'This is how ClearView will refer to your business.', type: 'text', ph: 'Business name' },
  { key: 'sector', q: () => 'Nice name. What sector does it belong to?', why: 'ClearView watches different news and prices for each sector.', type: 'options', options: SECTORS, other: true },
  { key: 'makes', q: () => 'What do you make, and who do you sell to?', why: 'A rough answer is enough. You can correct it later.', type: 'text', ph: 'e.g. Plastic packaging for food and pharma companies', area: true },
  { key: 'place', q: () => 'Where do you operate?', why: 'Weather, rules and prices depend on the place.', type: 'text', ph: 'City and state' },
  { key: 'files', q: () => 'Got any records handy? Drop them here. Messy is fine.', why: 'Stock, suppliers, orders, anything you have. You review everything before it is saved.', type: 'files' },
]
const MARKERS = ['#1c2f6b', '#141414', '#2f8a57', '#c0392b', '#e0861a', '#7a4bb5']

export default function Onboarding({ onDone }) {
  const [i, setI] = useState(0)
  const [a, setA] = useState({})
  const [files, setFiles] = useState([])
  const [over, setOver] = useState(false)
  const inputRef = useRef(null)
  const [saving, setSaving] = useState(false)
  const [err, setErr] = useState('')

  const finish = () => {
  setSaving(true);
  setErr('');

  onDone({
    ...a,
    files,
  });

  setSaving(false);
};
  const total = STEPS.length + 1
  const step = STEPS[i]
  const canNext =
  !step ||
  step.type === 'files' ||
  (
    (a[step.key] || '').trim().length > 0 &&
    (
      step.key !== 'email' ||
      /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(a.email || '')
    )
  );
  useEffect(() => { const t = setTimeout(() => inputRef.current?.focus(), 500); return () => clearTimeout(t) }, [i])
  const next = () => canNext && setI((x) => Math.min(x + 1, total - 1))
  const set = (v) => setA((p) => ({ ...p, [step.key]: v }))
  const addFiles = (l) => setFiles((p) => [...p, ...Array.from(l).map((f) => f.name)])
  const onKey = (e) => { if (e.key === 'Enter' && !(step?.area && e.shiftKey)) { e.preventDefault(); next() } }

  const body = (s, idx) => {
    const v = a[s.key] || ''
    const ref = idx === i ? inputRef : null
    return (
      <>
        <h1 className="ink">{s.q(a)}</h1>
        <svg className="underline" viewBox="0 0 240 12" aria-hidden><path d="M2 8 C40 2, 80 11, 120 6 S200 3, 238 7" fill="none" stroke="#2f8a57" strokeWidth="3" strokeLinecap="round" /></svg>
        {s.type === 'text' && (s.area
          ? <textarea ref={ref} className="box" rows={3} placeholder={s.ph} value={v} onChange={(e) => set(e.target.value)} onKeyDown={onKey} />
          : <input ref={ref} className="box" placeholder={s.ph} value={v} onChange={(e) => set(e.target.value)} onKeyDown={onKey} />)}
        {s.type === 'options' && (<>
          <div className="chips">{s.options.map((o) => <button key={o} className={'chip' + (v === o ? ' on' : '')} onClick={() => set(o)} onKeyDown={(e) => { if (e.key === 'Enter' && v === o) { e.preventDefault(); next() } }}>{o}</button>)}</div>
          {s.other && <input className="box small" placeholder="Something else? Type it here" value={s.options.includes(v) ? '' : v} onChange={(e) => set(e.target.value)} onKeyDown={onKey} />}
        </>)}
        {s.type === 'files' && (<>
          <label className={'drop' + (over ? ' over' : '')} onDragOver={(e) => { e.preventDefault(); setOver(true) }} onDragLeave={() => setOver(false)}
            onDrop={(e) => { e.preventDefault(); setOver(false); addFiles(e.dataTransfer.files) }}>
            <input type="file" multiple hidden onChange={(e) => addFiles(e.target.files)} />
            <strong>Drag files here, or click to browse</strong>
            <span>CSV, XLSX, PDF, DOC, PPT</span>
          </label>
          {files.length > 0 && <ul className="files">{files.map((f, k) => <li key={k}>{f}</li>)}</ul>}
        </>)}
        <p className="why">{s.why}</p>
      </>
    )
  }

  return (
    <main className="board">
      <header className="top"><Logo /><span className="count">{i < total - 1 ? `Question ${i + 1} of ${STEPS.length}` : 'Done'}</span></header>
      <div className="progress" aria-hidden><span style={{ width: `${(i / (total - 1)) * 100}%` }} /></div>
      {[...STEPS, { key: 'end' }].map((s, idx) => (
        <section key={s.key} className="step" aria-hidden={idx !== i}
          style={{ transform: `translate(${(idx - i) * 60}vw, ${(idx - i) * 5}vh)`, opacity: idx === i ? 1 : 0, pointerEvents: idx === i ? 'auto' : 'none' }}>
          <div className="inner">
            {s.key === 'end' ? (<>
              <h1 className="ink">All set, {a.name}. Let’s look at {a.business}.</h1>
              <div className="summary">
                {[['Business', a.business], ['Sector', a.sector], ['Makes', a.makes], ['Location', a.place], ['Records added', files.length ? `${files.length} file(s)` : 'None yet']].map(([k, v]) => <p key={k}><span>{k}</span>{v}</p>)}
              </div>
              {err && <p className="why" style={{ color: '#c0392b' }}>{err}</p>}
     <div className="row">
       <button className="next" disabled={saving} onClick={finish}>
         {saving ? 'Saving...' : 'Open ClearView'}
       </button>
       <button className="back" disabled={saving} onClick={() => setI(i - 1)}>Back</button>
     </div>
            </>) : (<>
              {body(s, idx)}
              <div className="row">
                <button className="next" disabled={!canNext} onClick={next}>{s.type === 'files' && !files.length ? 'Skip for now' : 'Next'}</button>
                {idx > 0 && <button className="back" onClick={() => setI(idx - 1)}>Back</button>}
                {s.type !== 'files' && <span className="hint">or press Enter</span>}
              </div>
            </>)}
          </div>
        </section>
      ))}
      <footer className="tray">
        <div className="markers" aria-hidden>{MARKERS.map((c) => <i key={c} style={{ background: c }} />)}</div>
        <span>🔒 Your business records stay on this computer.</span>
      </footer>
    </main>
  )
}
