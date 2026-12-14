import { Navigate, useLocation } from 'react-router-dom';

/** Preserve saved ticket links while the page moves into Quality Assurance. */
export default function LegacyQualityTicketsRedirect() {
  const { search } = useLocation();
  const params = new URLSearchParams(search);
  params.set('view', 'tickets');
  return <Navigate to={{ pathname: '/curriculum/quality-demo', search: params.toString() }} replace />;
}
