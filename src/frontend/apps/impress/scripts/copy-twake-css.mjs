/**
 * Puts the variables of @linagora/twake-css next to the Twake theme sheet
 * (public/twake-theme/theme.css), which imports them: vars.css as the package
 * gives it, and ramp.css, the steps of Primary that vars.css does not expose.
 * A missing file fails the build: every colour of the sheet depends on them.
 */
import { copyFileSync, readFileSync, writeFileSync } from 'fs';
import { createRequire } from 'module';
import { dirname, resolve } from 'path';
import { fileURLToPath } from 'url';

const __dirname = dirname(fileURLToPath(import.meta.url));
const require = createRequire(import.meta.url);
const dest = resolve(__dirname, '../public/twake-theme');

copyFileSync(
  require.resolve('@linagora/twake-css/dist/vars.css'),
  resolve(dest, 'vars.css'),
);

// shortcut: the steps of Primary come from palette.json while vars.css only
// has light, main and dark; drop ramp.css once twake-css exposes the ramp.
const { Primary } = JSON.parse(
  readFileSync(require.resolve('@linagora/twake-css/palette.json'), 'utf8'),
);
const steps = Object.entries(Primary).filter(([step]) => /^\d+$/.test(step));
if (steps.length !== 10) {
  throw new Error(`twake-css: Primary has ${steps.length} steps, 10 expected`);
}
writeFileSync(
  resolve(dest, 'ramp.css'),
  [
    '/* Written by scripts/copy-twake-css.mjs from the palette.json of @linagora/twake-css */',
    ':root {',
    ...steps.map(
      ([step, color]) => `  --twake-docs-primary-${step}: ${color};`,
    ),
    '}',
    '',
  ].join('\n'),
);

console.log('✔ twake-css copied to public/twake-theme (vars.css, ramp.css)');
