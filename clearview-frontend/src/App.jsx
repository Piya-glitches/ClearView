
import { useEffect, useState } from 'react';
import Onboarding from './Onboarding.jsx';
import Dashboard from './Dashboard.jsx';
import {
  createWorkspace,
  getCurrentWorkspace,
  getToken,
  clearToken,
} from './api.js';

const PROFILE_KEY = 'clearview.profile';

function readProfile() {
  try {
    return JSON.parse(localStorage.getItem(PROFILE_KEY));
  } catch {
    return null;
  }
}

export default function App() {
  const [profile, setProfile] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  useEffect(() => {
    let active = true;

    async function restoreSession() {
      if (!getToken()) {
        setLoading(false);
        return;
      }

      try {
        await getCurrentWorkspace();

        if (active) setProfile(readProfile());
      } catch (err) {
        clearToken();
        localStorage.removeItem(PROFILE_KEY);
        if (active) setError(`Session expired: ${err.message}`);
      } finally {
        if (active) setLoading(false);
      }
    }

    restoreSession();
    return () => { active = false; };
  }, []);

  async function finishOnboarding(details) {
    setError('');

    try {
      await createWorkspace({
        email: details.email.trim().toLowerCase(),
        owner_name: details.name.trim(),
        language: details.lang === 'हिन्दी' ? 'hi' : 'en',
      });

      localStorage.setItem(PROFILE_KEY, JSON.stringify(details));
      setProfile(details);
    } catch (err) {
      setError(
        err.status === 409
          ? 'A workspace already exists for this email. Try another email.'
          : err.message
      );
    }
  }

  function reset() {
    clearToken();
    localStorage.removeItem(PROFILE_KEY);
    setProfile(null);
    setError('');
  }

  if (loading) return <p>Restoring ClearView session...</p>;

  return (
    <>
      {error && <p role="alert">{error}</p>}
      {profile
        ? <Dashboard profile={profile} onReset={reset} />
        : <Onboarding onDone={finishOnboarding} />}
    </>
  );
}
