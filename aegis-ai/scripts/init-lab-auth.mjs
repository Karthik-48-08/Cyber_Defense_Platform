import { randomBytes } from 'node:crypto';
import { mkdir, writeFile } from 'node:fs/promises';

const directory = new URL('../.lab-auth/', import.meta.url);
await mkdir(directory, { recursive: true });
const password = () => 'Ae7!' + randomBytes(24).toString('hex');
const values = {
  AEGIS_LAB_JWT_SECRET: randomBytes(48).toString('hex'),
  AEGIS_LAB_ADMIN_PASSWORD: password(),
  AEGIS_LAB_ADMIN_ROTATED: password(),
  AEGIS_LAB_ANALYST_PASSWORD: password(),
  AEGIS_LAB_REVIEWER_PASSWORD: password(),
};
try {
  await writeFile(new URL('lab.env', directory), Object.entries(values).map(([key, value]) => key + '=' + value + '\n').join(''),
    { flag: 'wx', mode: 0o600 });
  console.log('Created private laboratory authentication configuration.');
} catch (error) {
  if (error.code !== 'EEXIST') throw error;
  console.log('Using the existing private laboratory authentication configuration.');
}
