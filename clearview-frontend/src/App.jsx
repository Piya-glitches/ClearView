import { useState } from 'react'
import Onboarding from './Onboarding.jsx'
import Dashboard from './Dashboard.jsx'

export default function App() {
  const [profile, setProfile] = useState(() => {
    try { return JSON.parse(localStorage.getItem('clearview.profile')) } catch { return null }
  })
  const finish = (p) => { localStorage.setItem('clearview.profile', JSON.stringify(p)); setProfile(p) }
  const reset = () => { localStorage.removeItem('clearview.profile'); setProfile(null) }
  return profile ? <Dashboard profile={profile} onReset={reset} /> : <Onboarding onDone={finish} />
}
