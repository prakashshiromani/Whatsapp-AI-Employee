import { DhachaScreen } from '../components/DhachaScreen';
import { useI18n } from '../i18n';

export function BookingsScreen() {
  const { t } = useI18n();
  return <DhachaScreen title={t('bookings.title')} note={t('app.bookings_note')} />;
}
