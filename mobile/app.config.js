// Audit3 hissa D — push taiyaari, file na ho to crash nahi.
//
// Pehle app.json me android.googleServicesFile hamesha laga tha;
// google-services.json repo me hai hi nahi, isliye EAS build wahi
// ruk jata. Ab ye dynamic config:
// - google-services.json asal me maujood ho tabhi lagta hai,
//   na ho to saaf warning ke saath build aage badhta hai
//   (push kaam nahi karega, app chalegi — sach warning me hai).
// - EAS projectId env EAS_PROJECT_ID se extra.eas.projectId me
//   jata hai; na ho to warning, crash nahi. Asal projectId aur
//   google-services.json bahar ke account ka kaam hai
//   (Firebase/EAS) — CHANGES.md ki alag list dekho.
const fs = require('fs');
const path = require('path');

module.exports = ({ config }) => {
  const next = { ...config };
  next.android = { ...(config.android || {}) };

  const googleServices = path.join(__dirname, 'google-services.json');
  if (fs.existsSync(googleServices)) {
    next.android.googleServicesFile = './google-services.json';
  } else {
    delete next.android.googleServicesFile;
    console.warn(
      '[push] google-services.json nahi mili — Android push band ' +
        'rahega, app chalegi. Firebase se file laakar mobile/ me rakho.',
    );
  }

  const projectId = (process.env.EAS_PROJECT_ID || '').trim();
  next.extra = { ...(config.extra || {}) };
  if (projectId) {
    next.extra.eas = { ...(next.extra.eas || {}), projectId };
  } else if (!next.extra.eas?.projectId) {
    console.warn(
      '[push] EAS_PROJECT_ID set nahi hai — push token nahi milega. ' +
        'EAS project banakar projectId env me do.',
    );
  }
  return next;
};
