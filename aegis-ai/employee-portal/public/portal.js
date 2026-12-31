const $ = id => document.getElementById(id);
const loginForm = $('login-form');
const leaveForm = $('leave-form');
let user;
let people = [];

async function request(path, method = 'GET', body) {
  const response = await fetch(`/api/${path}`, {
    method,
    ...(body === undefined ? {} : { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
  });
  const result = await response.json();
  if (!response.ok) {
    if (response.status === 401 && user) setUser(null);
    throw new Error(result.error || 'The request could not be completed.');
  }
  return result;
}

function node(tag, text, className) {
  const result = document.createElement(tag);
  if (text) result.textContent = text;
  if (className) result.className = className;
  return result;
}

async function run(button, status, operation) {
  button.disabled = true;
  status.textContent = '';
  try { await operation(); }
  catch (error) { status.textContent = error.message; }
  finally { button.disabled = false; }
}

function setUser(next) {
  user = next;
  $('login-page').hidden = Boolean(user);
  $('workspace').hidden = !user;
  $('account').hidden = !user;
  $('admin-nav').hidden = user?.role !== 'admin';
  $('review').hidden = user?.role !== 'admin';
  $('role').textContent = user?.role === 'admin' ? 'Administrator' : 'Employee';
  if (!user) {
    people = [];
    for (const id of ['directory-list', 'leave-list', 'review-list']) $(id).replaceChildren();
    return;
  }
  $('profile-name').textContent = user.name;
  $('profile-title').textContent = `${user.title} · ${user.department}`;
  $('profile-email').textContent = user.email;
  $('profile-avatar').textContent = user.name.split(' ').map(part => part[0]).join('').slice(0, 2);
}

function renderDirectory() {
  const department = $('department').value;
  $('directory-list').replaceChildren(...people.filter(person => !department || person.department === department).map(person => {
    const item = node('li');
    item.append(node('strong', person.name), node('span', person.title), node('span', person.department));
    return item;
  }));
}

function renderLeave(target, records, admin = false) {
  $(target).replaceChildren();
  if (!records.length) $(target).append(node('li', admin ? 'No leave requests to review.' : 'You have no leave requests.'));
  for (const record of records) {
    const item = node('li');
    const description = node('div');
    const dates = `${record.start_date} to ${record.end_date}`;
    description.append(node('strong', admin ? record.employee_name : dates));
    if (admin) description.append(node('span', dates, 'detail'));
    const state = node('span', record.state[0].toUpperCase() + record.state.slice(1), 'state');
    item.append(description, state);
    if (admin && record.state === 'pending') {
      const actions = node('div', '', 'actions');
      for (const [label, decision] of [['Approve', 'approved'], ['Decline', 'declined']]) {
        const button = node('button', label, decision === 'declined' ? 'secondary' : '');
        button.type = 'button';
        button.setAttribute('aria-label', `${label} request for ${record.employee_name}, ${dates}`);
        button.addEventListener('click', () => run(button, $('workspace-status'), async () => {
          await request(`admin/leave/${record.id}/decision`, 'POST', { decision });
          await refreshLeave();
        }));
        actions.append(button);
      }
      item.append(actions);
    }
    $(target).append(item);
  }
}

async function refreshLeave() {
  const isAdmin = user?.role === 'admin';
  const [personal, review] = await Promise.all([request('leave'), isAdmin ? request('admin/leave') : null]);
  renderLeave('leave-list', personal.requests);
  if (review) renderLeave('review-list', review.requests, true);
}

async function openWorkspace() {
  const [profile, directory] = await Promise.all([request('profile'), request('directory')]);
  if (!user) return;
  setUser(profile.user);
  people = directory.employees;
  $('department').replaceChildren(new Option('All departments', ''), ...directory.departments.map(name => new Option(name, name)));
  renderDirectory();
  await refreshLeave();
}

$('department').addEventListener('change', renderDirectory);
loginForm.addEventListener('submit', event => {
  event.preventDefault();
  void run(loginForm.querySelector('button'), $('login-status'), async () => {
    const email = loginForm.elements.email.value;
    const password = loginForm.elements.password.value;
    const result = await request('login', 'POST', { email, password });
    loginForm.reset();
    setUser(result.user);
    try { await openWorkspace(); } catch (error) { $('workspace-status').textContent = error.message; }
  });
});
$('logout').addEventListener('click', () => run($('logout'), $('workspace-status'), async () => {
  await request('logout', 'POST', {});
  setUser(null);
  $('login-status').textContent = 'Signed out.';
}));
leaveForm.addEventListener('submit', event => {
  event.preventDefault();
  void run(leaveForm.querySelector('button'), $('workspace-status'), async () => {
    await request('leave', 'POST', { startDate: leaveForm.elements.startDate.value, endDate: leaveForm.elements.endDate.value });
    leaveForm.reset();
    await refreshLeave();
    $('workspace-status').textContent = 'Leave request submitted.';
  });
});

request('session').then(async result => {
  setUser(result.user);
  if (user) await openWorkspace();
}).catch(error => { $(user ? 'workspace-status' : 'login-status').textContent = error.message; });
