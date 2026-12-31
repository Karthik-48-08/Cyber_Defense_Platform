const $ = id => document.getElementById(id);
const money = cents => new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' }).format(cents / 100);
const accountDialog = $('account-dialog');
const cartDialog = $('cart-dialog');
const form = $('auth-form');
let user = null;
let cart = { lines: [], totalCents: 0 };
let creating = false;
let queuedProduct;
let openBagAfterSignIn = false;
let noticeTimer;

function element(tag, className, value) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (value) node.textContent = value;
  return node;
}

async function api(path, method = 'GET', data) {
  const response = await fetch(`/api/${path}`, {
    method,
    ...(data === undefined ? {} : { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) }),
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || 'The request could not be completed.');
  return result;
}

function notify(message) {
  clearTimeout(noticeTimer);
  $('notice').hidden = false;
  $('notice').textContent = message;
  noticeTimer = setTimeout(() => { $('notice').hidden = true; }, 3500);
}

async function busy(button, action, showError = notify) {
  button.disabled = true;
  try { await action(); }
  catch (error) { showError(error.message); }
  finally { button.disabled = false; }
}

function displayCart(next) {
  cart = next;
  $('bag-count').textContent = cart.lines.reduce((sum, item) => sum + item.quantity, 0);
  $('cart-total').textContent = money(cart.totalCents);
  $('place-order').disabled = !cart.lines.length;
  $('cart-lines').replaceChildren();
  if (!cart.lines.length) $('cart-lines').append(element('p', '', 'Your bag is empty.'));
  for (const item of cart.lines) {
    const line = element('div', 'cart-line');
    const qty = element('select');
    qty.setAttribute('aria-label', `Quantity for ${item.name}`);
    for (let number = 0; number <= 20; number++) qty.add(new Option(number ? String(number) : 'Remove', String(number)));
    qty.value = item.quantity;
    qty.addEventListener('change', () => busy(qty, async () => {
      setOrderMessage('');
      displayCart(await api('cart', 'PUT', { productId: item.id, quantity: Number(qty.value) }));
    }, error => { qty.value = item.quantity; setOrderMessage(error); }));
    line.append(element('strong', '', item.name), qty, element('span', '', money(item.subtotalCents)));
    $('cart-lines').append(line);
  }
}

function renderProducts(products) {
  $('product-count').textContent = `${products.length} items`;
  $('catalog-status').hidden = true;
  $('products').replaceChildren(...products.map(product => {
    const card = element('article', 'product-card');
    const line = element('div', 'product-line');
    line.append(element('h3', '', product.name), element('span', '', money(product.cents)));
    const add = element('button', 'button', 'Add to bag');
    add.type = 'button';
    add.setAttribute('aria-label', `Add ${product.name} to bag`);
    add.addEventListener('click', () => {
      if (!user) { queuedProduct = product; openAccount(); }
      else void busy(add, () => addProduct(product));
    });
    const photo = element('div', `product-photo photo-${product.photo}`);
    photo.setAttribute('role', 'img');
    photo.setAttribute('aria-label', product.name);
    card.append(photo, element('p', 'product-category', product.category), line,
      element('p', 'product-description', product.description), add);
    return card;
  }));
}

async function addProduct(product) {
  const quantity = (cart.lines.find(item => item.id === product.id)?.quantity ?? 0) + 1;
  displayCart(await api('cart', 'PUT', { productId: product.id, quantity }));
  notify(`${product.name} added to your bag.`);
}

function setAccountMessage(message) { $('account-message').textContent = message; }
function setOrderMessage(message) { $('order-message').textContent = message; }

function setMode(register) {
  creating = register;
  $('account-title').textContent = user ? 'Your account' : register ? 'Create an account' : 'Sign in';
  $('auth-submit').textContent = register ? 'Create account' : 'Sign in';
  $('auth-mode').textContent = register ? 'Back to sign in' : 'Create an account';
  form.elements.password.autocomplete = register ? 'new-password' : 'current-password';
}

function setUser(next) {
  user = next;
  $('account').textContent = user ? 'Account' : 'Sign in';
  $('signed-in').hidden = !user;
  $('account-email').textContent = user?.email ?? '';
  form.hidden = Boolean(user);
  setMode(false);
}

function openAccount() {
  setAccountMessage('');
  setMode(false);
  accountDialog.showModal();
}

async function openBag() {
  setOrderMessage('');
  if (!user) { openBagAfterSignIn = true; openAccount(); return; }
  displayCart(await api('cart'));
  cartDialog.showModal();
}

$('account').addEventListener('click', openAccount);
$('open-cart').addEventListener('click', () => busy($('open-cart'), openBag));
$('auth-mode').addEventListener('click', () => { setAccountMessage(''); setMode(!creating); });
for (const button of document.querySelectorAll('[data-close]')) {
  button.addEventListener('click', () => $(button.dataset.close).close());
}
accountDialog.addEventListener('close', () => {
  queuedProduct = undefined;
  openBagAfterSignIn = false;
  form.elements.password.value = '';
});

form.addEventListener('submit', event => {
  event.preventDefault();
  setAccountMessage('');
  const email = form.elements.email.value;
  const password = form.elements.password.value;
  void busy($('auth-submit'), async () => {
    if (creating) {
      await api('register', 'POST', { email, password });
      form.elements.password.value = '';
      setMode(false);
      setAccountMessage('Account created. Sign in to continue.');
      form.elements.password.focus();
      return;
    }
    setUser(await api('login', 'POST', { email, password }));
    const request = queuedProduct;
    const viewBag = openBagAfterSignIn;
    accountDialog.close();
    try {
      displayCart(await api('cart'));
      if (request) await addProduct(request);
      if (viewBag) await openBag();
    } catch (error) { notify(error.message); }
  }, setAccountMessage);
});

$('sign-out').addEventListener('click', () => busy($('sign-out'), async () => {
  await api('logout', 'POST', {});
  setUser(null);
  displayCart({ lines: [], totalCents: 0 });
  accountDialog.close();
  notify('Signed out.');
}, setAccountMessage));

$('place-order').addEventListener('click', async () => {
  setOrderMessage('');
  await busy($('place-order'), async () => {
    const order = await api('orders', 'POST', {});
    displayCart({ lines: [], totalCents: 0 });
    setOrderMessage(`Mock order ${order.id.slice(0, 8).toUpperCase()} placed for ${money(order.totalCents)}.`);
  }, setOrderMessage);
  $('place-order').disabled = !cart.lines.length;
});

api('products').then(result => renderProducts(result.products)).catch(error => { $('catalog-status').textContent = error.message; });
api('session').then(async result => {
  setUser(result.user);
  if (user) displayCart(await api('cart'));
}).catch(error => notify(error.message));
