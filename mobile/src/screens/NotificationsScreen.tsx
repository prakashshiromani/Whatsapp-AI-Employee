import { DhachaScreen } from '../components/DhachaScreen';
import { useI18n } from '../i18n';

export function NotificationsScreen() {
  const { t } = useI18n();
  return <DhachaScreen title={t('notifications.title')} note={t('app.notifications_note')} />;
}
