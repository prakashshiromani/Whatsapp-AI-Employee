import { DhachaScreen } from '../components/DhachaScreen';
import { useI18n } from '../i18n';

export function ApprovalsScreen() {
  const { t } = useI18n();
  return <DhachaScreen title={t('approvals.title')} note={t('app.approvals_note')} />;
}
