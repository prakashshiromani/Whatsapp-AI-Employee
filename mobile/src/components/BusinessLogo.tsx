// Business logo avatar — logo ho to wahi image (gol, web topbar
// jaisa), na ho ya load fail ho to naam ke pehle akshar.
// Logo URL me hash hai, isliye naya logo upload hote hi purani
// cached image nahi dikhti. Image Authorization header ke saath
// aati hai (logo sirf apne business ko milta hai).
import { useEffect, useState } from 'react';
import { Image, StyleSheet, View } from 'react-native';

import { logoImageSource } from '../api/client';
import { colors } from '../theme';
import { Ini } from './DataUi';

export function BusinessLogo({
  logoUrl,
  name,
  size = 48,
  square = false,
}: {
  logoUrl?: string | null;
  name: string;
  size?: number;
  square?: boolean;
}) {
  const [source, setSource] = useState<{
    uri: string;
    headers: Record<string, string>;
  } | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let alive = true;
    setFailed(false);
    setSource(null);
    if (!logoUrl) return;
    logoImageSource(logoUrl)
      .then((s) => {
        if (alive) setSource(s);
      })
      .catch(() => {
        if (alive) setFailed(true);
      });
    return () => {
      alive = false;
    };
  }, [logoUrl]);

  if (!logoUrl || failed || !source) {
    return <Ini name={name} size={size} />;
  }
  return (
    <View
      style={[
        styles.wrap,
        {
          width: size,
          height: size,
          borderRadius: square ? Math.round(size * 0.28) : size / 2,
        },
      ]}
    >
      <Image
        source={source}
        style={styles.img}
        resizeMode="cover"
        accessibilityLabel={name}
        onError={() => setFailed(true)}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  wrap: {
    overflow: 'hidden',
    backgroundColor: colors.surface2,
    borderWidth: 1,
    borderColor: colors.line,
    flexShrink: 0,
  },
  img: { width: '100%', height: '100%' },
});
