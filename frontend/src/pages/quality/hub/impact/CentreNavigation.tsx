import { Link, useSearchParams } from 'react-router-dom';
import { X } from 'lucide-react';
import { centreLink, sections, type Identity } from './centreLinks';
import s from './Impact.module.css';

export function Sidebar({ page, identity, close }: {
  page: string; identity?: Identity; close?: () => void;
}) {
  const [params] = useSearchParams();
  return <div className={s.column}>
    <div className={s.brand}>
      <span>KBC</span><div><strong>Evidence Centre</strong><small>Kent Business College</small></div>
      {close && <button onClick={close} aria-label="Close navigation"><X size={18}/></button>}
    </div>
    <nav aria-label="Evidence Centre">
      {sections.map(({ heading, items }) => <div key={heading}>
        {heading && <p>{heading}</p>}
        {items.map(([key, title, Icon]) =>
          <Link key={key} to={centreLink(params, key)}
            aria-current={page === key ? 'page' : undefined} onClick={close}>
            <Icon size={15} aria-hidden="true"/>{title}
          </Link>)}
      </div>)}
    </nav>
    {identity && <footer>Signed in as {identity.email}<br/>Role: {identity.role}</footer>}
  </div>;
}
