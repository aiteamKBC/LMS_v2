import type { ReactNode } from 'react';
import { useSearchParams } from 'react-router-dom';
import { QualityWorkspaceFrame } from '../ManagerWorkspace';
import { HUB_MODES } from '../location';
import type { HubMode } from '../contracts';
import { centreLink, sections } from './centreLinks';
import s from './Impact.module.css';

const navigation = sections.map(({ heading, items }) => ({
  label: heading || 'Your workspace',
  items: items.map(([id, label, icon]) => ({ id, label, icon })),
}));

export type CentreProps = {
  modes: HubMode[];
  userName?: string;
  onLogout?: () => void;
  workspaceSwitcher?: ReactNode;
};

export function EvidenceWorkspace({ page, presenting, modes, children, ...account }: CentreProps & {
  page: string;
  presenting: boolean;
  children: ReactNode;
}) {
  const [params] = useSearchParams();
  return <div className={s.frame} data-present={presenting}>
    <QualityWorkspaceFrame mode="executive" title="Quality & Impact" page={page}
      sections={navigation} navigationLabel="Evidence Centre" linkBrand={false} presenting={presenting}
      pageHref={key => centreLink(params, key)}
      modes={HUB_MODES.filter(item => modes.includes(item.id))}
      modeHref={mode => mode === 'executive' ? '?' + params : '?mode=' + mode}
      {...account}>
      {children}
    </QualityWorkspaceFrame>
  </div>;
}
