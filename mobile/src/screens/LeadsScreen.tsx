import { DhachaScreen } from '../components/DhachaScreen';
import { useI18n } from '../i18n';

export function LeadsScreen() {
  const { t } = useI18n();
  return <DhachaScreen title={t('leads.title')} note={t('app.leads_note')} />;
}
