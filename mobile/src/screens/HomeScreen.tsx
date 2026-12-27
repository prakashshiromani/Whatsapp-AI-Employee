import { DhachaScreen } from '../components/DhachaScreen';
import { useI18n } from '../i18n';

export function HomeScreen() {
  const { t } = useI18n();
  return <DhachaScreen title={t('home.title')} note={t('app.home_note')} />;
}
