const state = { menu: [], cart: new Map(), category: "Все" };
const rub = (value) => new Intl.NumberFormat("ru-RU", { style: "currency", currency: "RUB", maximumFractionDigits: 0 }).format(value);
const $ = (selector) => document.querySelector(selector);

async function load() {
  const [menuResponse, configResponse] = await Promise.all([fetch("/api/menu"), fetch("/api/config")]);
  if (!menuResponse.ok || !configResponse.ok) throw new Error("Не удалось загрузить меню");
  state.menu = await menuResponse.json();
  const config = await configResponse.json();
  $("#hours-label").textContent = config.is_open ? "Открыты · 09:00–23:00" : "Откроемся в 09:00";
  if (!config.is_open) $("#hours-label").previousElementSibling.style.background = "#d88b58";
  renderCategories();
  renderMenu();
  updateCart();
  const orderId = new URLSearchParams(location.search).get("order");
  if (orderId) showOrderStatus(orderId);
}
function renderCategories() {
  const categories = ["Все", ...new Set(state.menu.map((dish) => dish.category))];
  $("#categories").innerHTML = categories.map((category) =>
    `<button class="category-button ${category === state.category ? "active" : ""}" type="button" data-category="${category}">${category}</button>`
  ).join("");
  $("#categories").querySelectorAll("button").forEach((button) => {
    button.addEventListener("click", () => {
      state.category = button.dataset.category;
      renderCategories();
      renderMenu();
    });
  });
}
function renderMenu() {
  const dishes = state.category === "Все" ? state.menu : state.menu.filter((dish) => dish.category === state.category);
  $("#menu-grid").innerHTML = dishes.map((dish) => `
    <article class="dish">
      <div class="dish-art"><span class="dish-emoji" aria-hidden="true">${dish.emoji}</span></div>
      <div class="dish-content">
        <span class="dish-category">${dish.category}</span><h3>${dish.name}</h3>
        <p>${dish.description}</p>
        <div class="dish-bottom"><span class="dish-price">${rub(dish.price)}</span>
          <button class="add-button" type="button" aria-label="Добавить: ${dish.name}" data-add="${dish.id}">+</button></div>
      </div>
    </article>`
  ).join("");
  $("#menu-grid").querySelectorAll("[data-add]").forEach((button) => button.addEventListener("click", () => {
    const id = button.dataset.add;
    state.cart.set(id, (state.cart.get(id) || 0) + 1);
    updateCart();
  }));
}
function updateCart() {
  const entries = [...state.cart.entries()];
  const count = entries.reduce((sum, [, quantity]) => sum + quantity, 0);
  const total = entries.reduce((sum, [id, quantity]) => sum + state.menu.find((dish) => dish.id === id).price * quantity, 0);
  $("#header-count").textContent = count;
  $("#total").textContent = rub(total);
  $("#cart-lines").innerHTML = entries.length ? entries.map(([id, quantity]) => {
    const dish = state.menu.find((item) => item.id === id);
    return `<div class="cart-line"><div class="cart-left"><span>${dish.name}</span><span class="muted">${rub(dish.price)}</span></div>
      <div class="quantity"><button type="button" data-dec="${id}" aria-label="Убрать одну порцию ${dish.name}">−</button><span>${quantity}</span><button type="button" data-inc="${id}" aria-label="Добавить одну порцию ${dish.name}">+</button></div>
    </div>`;
  }).join("") : '<p class="empty-cart">Корзина пока пуста. Добавьте что-нибудь вкусное из меню.</p>';
  $("#cart-lines").querySelectorAll("[data-inc]").forEach((button) => button.addEventListener("click", () => {
    const id = button.dataset.inc; state.cart.set(id, state.cart.get(id) + 1); updateCart();
  }));
  $("#cart-lines").querySelectorAll("[data-dec]").forEach((button) => button.addEventListener("click", () => {
    const id = button.dataset.dec; const next = state.cart.get(id) - 1;
    if (next) state.cart.set(id, next); else state.cart.delete(id);
    updateCart();
  }));
  $("#header-cart").setAttribute("aria-label", `Корзина, ${count} блюд`);
  $("#header-cart").textContent = `Корзина ${count}`;
}
document.querySelectorAll('input[name="fulfillment"]').forEach((input) => input.addEventListener("change", () => {
  const isDelivery = document.querySelector('input[name="fulfillment"]:checked').value === "delivery";
  $("#address-field").classList.toggle("hidden", !isDelivery);
  $("#address-field input").required = isDelivery;
}));
$("#order-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const message = $("#form-message");
  const button = $(".submit-order");
  message.classList.remove("success");
  if (!state.cart.size) { message.textContent = "Добавьте блюда в корзину перед оформлением."; return; }
  const data = new FormData(event.currentTarget);
  const payload = {
    items: [...state.cart.entries()].map(([id, quantity]) => ({ id, quantity })),
    fulfillment: data.get("fulfillment"),
    payment_method: data.get("payment_method"),
    name: data.get("name").trim(),
    phone: data.get("phone").trim(),
    address: data.get("address").trim() || null,
    comment: data.get("comment").trim() || null
  };
  button.disabled = true;
  button.innerHTML = "Создаём заказ… <span>⌛</span>";
  message.textContent = "";
  try {
    const response = await fetch("/api/orders", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || "Не удалось оформить заказ");
    location.assign(result.confirmation_url);
  } catch (error) {
    message.textContent = error.message;
    button.disabled = false;
    button.innerHTML = 'Перейти к оплате <span>→</span>';
  }
});
async function showOrderStatus(orderId) {
  const message = $("#form-message");
  try {
    const response = await fetch(`/api/orders/${encodeURIComponent(orderId)}`);
    const order = await response.json();
    if (response.ok) {
      message.classList.add("success");
      const labels = { succeeded: "Оплата прошла! Кафе получило ваш заказ.", pending: "Заказ создан. Проверяем статус оплаты…", canceled: "Платёж отменён. Вы можете оформить заказ заново." };
      message.textContent = labels[order.payment_status] || `Статус оплаты: ${order.payment_status}`;
    }
  } catch { message.textContent = "Заказ создан. Статус оплаты обновится после подтверждения."; }
}
load().catch(() => { $("#menu-grid").innerHTML = '<p class="muted">Не удалось загрузить меню. Обновите страницу.</p>'; });
