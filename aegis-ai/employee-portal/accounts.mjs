import { randomBytes } from 'node:crypto';
import { access, readFile, writeFile } from 'node:fs/promises';

export const employees = Object.freeze([
  { id: 'E-101', email: 'remy@example.test', name: 'Remy Calder', title: 'Design Associate', department: 'Design', role: 'employee' },
  { id: 'E-102', email: 'ava@example.test', name: 'Ava Holloway', title: 'People Operations Lead', department: 'People Operations', role: 'admin' },
  { id: 'E-103', email: 'niko@example.test', name: 'Niko Bell', title: 'Support Specialist', department: 'Customer Support', role: 'employee' },
]);

export async function loadDemoPasswords(credentialsFile, databaseFile) {
  try {
    const passwords = JSON.parse(await readFile(credentialsFile, 'utf8'));
    for (const employee of employees) {
      if (typeof passwords[employee.email] !== 'string' || passwords[employee.email].length < 16) {
        throw new Error('The local demo account file is invalid.');
      }
    }
    return passwords;
  } catch (error) {
    if (error.code !== 'ENOENT') throw error;
  }

  const databaseExists = await access(databaseFile).then(() => true, error => {
    if (error.code !== 'ENOENT') throw error;
    return false;
  });
  if (databaseExists) throw new Error('The existing employee database requires its original demo account file.');
  const passwords = Object.fromEntries(employees.map(employee => [employee.email, randomBytes(24).toString('base64url')]));
  await writeFile(credentialsFile, `${JSON.stringify(passwords, null, 2)}\n`, { mode: 0o600, flag: 'wx' });
  return passwords;
}
