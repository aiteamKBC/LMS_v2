import { useEffect, useRef, useState, type FormEvent } from 'react';
import { confirmMonthlyLearnerUnsubscribe } from '@/api/monthlyLearnerUnsubscribe';
import styles from './page.module.css';

type PageState = 'confirm' | 'pending' | 'success' | 'invalid' | 'error';
const tokenPattern = /^[0-9a-f]{64}$/;
const tokenKey = 'kbcMonthlyUnsubscribeToken';
const resultKey = 'kbcMonthlyUnsubscribeResult';

function historyData(): Record<string, unknown> {
  const state: unknown = window.history.state;
  return state && typeof state === 'object' ? { ...state } : {};
}

function readToken(): string {
  const url = new URL(window.location.href);
  const incoming = url.searchParams.get('token');
  if (incoming !== null) {
    url.searchParams.delete('token');
    const next = historyData();
    next[tokenKey] = incoming;
    delete next[resultKey];
    window.history.replaceState(next, '', url.pathname + url.search + url.hash);
    return incoming;
  }
  const saved = historyData()[tokenKey];
  return typeof saved === 'string' ? saved : '';
}

function rememberResult(result: 'success' | 'invalid') {
  const next = historyData();
  delete next[tokenKey];
  next[resultKey] = result;
  window.history.replaceState(next, '', window.location.href);
}

export default function MonthlyLearnerUnsubscribePage() {
  const [token] = useState(readToken);
  const [state, setState] = useState<PageState>(() => {
    const result = historyData()[resultKey];
    if (result === 'success' || result === 'invalid') return result;
    return tokenPattern.test(token) ? 'confirm' : 'invalid';
  });
  const submitting = useRef(false);

  useEffect(() => {
    const previousTitle = document.title;
    document.title = 'Monthly learner resources | Kent Business College';
    const tags = ['referrer', 'robots'].map(name => {
      let tag = document.querySelector<HTMLMetaElement>(`meta[name="${name}"]`);
      const created = !tag;
      const previous = tag?.content;
      if (!tag) {
        tag = document.createElement('meta');
        tag.name = name;
        document.head.append(tag);
      }
      tag.content = name === 'referrer' ? 'no-referrer' : 'noindex, nofollow';
      return { tag, created, previous };
    });
    return () => {
      document.title = previousTitle;
      tags.forEach(({ tag, created, previous }) => {
        if (created || tag.hasAttribute('data-kbc-unsubscribe')) tag.remove();
        else tag.content = previous ?? '';
      });
    };
  }, []);

  async function confirm(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (submitting.current || !tokenPattern.test(token)) return;
    submitting.current = true;
    setState('pending');
    try {
      const outcome = await confirmMonthlyLearnerUnsubscribe(token);
      rememberResult(outcome);
      setState(outcome);
    } catch {
      setState('error');
    } finally {
      submitting.current = false;
    }
  }

  return <main className={styles.page} data-audit="off">
    <div className={styles.frame}>
      <header className={styles.header}>
        <img src="/assets/kbc-logo.png" width="175" height="80" alt="Kent Business College" />
        <span>Monthly learner resources</span>
      </header>
      <section className={styles.card} aria-labelledby="unsubscribe-title" aria-live="polite">
        {state === 'success' ? <>
          <div className={styles.icon} aria-hidden="true">✓</div>
          <h1 id="unsubscribe-title">Unsubscribed</h1>
          <p>You have successfully unsubscribed from monthly learner resource reminders.</p>
          <p className={styles.note}>This will not affect essential college communications or access to learning resources.</p>
        </> : state === 'invalid' ? <>
          <h1 id="unsubscribe-title">Link unavailable</h1>
          <p>This unsubscribe link is invalid or no longer available.</p>
          <p className={styles.note}>Please contact your usual college support team if you need help.</p>
        </> : <>
          <p className={styles.eyebrow}>YOUR EMAIL PREFERENCES</p>
          <h1 id="unsubscribe-title">Confirm unsubscribe</h1>
          <p>Are you sure you want to stop receiving monthly learner resource reminders?</p>
          <p className={styles.note}>This will not affect essential college communications or access to learning resources.</p>
          {state === 'error' && <p role="alert" className={styles.error}>We could not save your preference. Please try again.</p>}
          <form onSubmit={confirm}>
            <button type="submit" disabled={state === 'pending'}>
              {state === 'pending' ? 'Saving your preference…' : 'Confirm unsubscribe'}
            </button>
          </form>
          <p className={styles.finePrint}>To keep receiving these reminders, simply close this page.</p>
        </>}
      </section>
      <footer className={styles.footer}>Kent Business College · Supporting your learning and wellbeing</footer>
    </div>
  </main>;
}
