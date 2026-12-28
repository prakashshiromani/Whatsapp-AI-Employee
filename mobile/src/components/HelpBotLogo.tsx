// Help Bot ka professional AI logo (Prakash, 28 Dec 2026) —
// neela gradient tile, safed glossy robot, cyan aankhein,
// antenna spark. Ek hi image har jagah: floating button,
// topbar, More row, chat header + mini avatar. Web par wahi
// image app/static/help-bot-logo.png se aati hai.
// Purana View-geometry robot hata diya gaya hai.
import { Image } from 'react-native';

const LOGO = require('../../assets/help-bot-logo.png');

type Variant = 'orb' | 'plain' | 'white';

export function HelpBotLogo({
  size = 24,
  variant = 'orb',
}: {
  size?: number;
  // Variant purane call-sites ke liye rakha hai; image har
  // jagah ek jaisi dikhti hai, rang badalne ki zaroorat nahi.
  variant?: Variant;
}) {
  void variant;
  return (
    <Image
      source={LOGO}
      style={{
        width: size,
        height: size,
        // Gola crop: floating button/avatar par gol, chhote
        // size par bhi tile ke kone saaf gol dikhte hain.
        borderRadius: size / 2,
      }}
      resizeMode="cover"
      accessibilityElementsHidden
      importantForAccessibility="no-hide-descendants"
    />
  );
}
