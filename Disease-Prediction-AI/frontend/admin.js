const $ = (id) => document.getElementById(id);
// Kept in sessionStorage so closing the tab logs the owner out.
const getToken = () => sessionStorage.getItem("adminToken");

function show(loggedIn) {
  $("admin-login").hidden = loggedIn;
  $("admin-panel").hidden = !loggedIn;
  if (!loggedIn) $("doctor-list").replaceChildren();
}

async function call(path, body) {
  const res = await fetch(path, {
    method: body ? "POST" : "GET",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${getToken() || ""}` },
    body: body && JSON.stringify(body),
  });
  const data = await res.json();
  if (!res.ok) {
    if (res.status === 401 && getToken()) {
      sessionStorage.removeItem("adminToken");
      show(false);
    }
    throw new Error(data.message);
  }
  return data;
}

async function run(action) {
  $("admin-message").textContent = "";
  try {
    await action();
  } catch (error) {
    $("admin-message").textContent = error.message || "Something went wrong. Please try again.";
  }
}

function element(tag, text, className) {
  const node = document.createElement(tag);
  node.textContent = text;
  if (className) node.className = className;
  return node;
}

function doctorStatus(doctor) {
  if (!doctor.active) return ["Blocked", "high-risk"];
  if (!doctor.registered) return ["Waiting for the doctor to register", "medium-risk"];
  const last = doctor.last_login ? new Date(doctor.last_login).toLocaleString() : "never";
  return [`Active, last login: ${last}`, "low-risk"];
}

function doctorCard(doctor) {
  const card = element("div", "", "record-item");
  const id = element("p", "Doctor ID: ");
  id.append(element("strong", doctor.doctor_id, "doctor-id"));
  card.append(element("h3", doctor.name), element("p", doctor.email), id, element("p", ...doctorStatus(doctor)));

  const buttons = element("div", "", "search-row");
  const button = (label, question, path) => {
    const node = element("button", label, "btn-secondary");
    node.addEventListener("click", () => run(async () => {
      if (!confirm(question)) return;
      await call(path, { email: doctor.email });
      await loadDoctors();
    }));
    buttons.append(node);
  };
  button(doctor.active ? "New ID" : "Unblock with new ID",
    `Create a new ID for ${doctor.name}? The old ID and password stop working and they must register again.`,
    "/admin/doctors/new-id");
  if (doctor.active) {
    button("Block", `Block ${doctor.name}? They lose access immediately.`, "/admin/doctors/block");
  }
  card.append(buttons);
  return card;
}

async function loadDoctors() {
  const { doctors } = await call("/admin/doctors");
  $("doctor-list").replaceChildren(
    ...(doctors.length ? doctors.map(doctorCard) : [element("p", "No doctors approved yet.")]));
  show(true);
}

$("admin-login-form").addEventListener("submit", (e) => {
  e.preventDefault();
  run(async () => {
    const data = await call("/admin/login", { email: $("admin-email").value, password: $("admin-password").value });
    sessionStorage.setItem("adminToken", data.token);
    e.target.reset();
    await loadDoctors();
  });
});

$("add-doctor").addEventListener("submit", (e) => {
  e.preventDefault();
  run(async () => {
    const { doctor } = await call("/admin/doctors", { name: $("doctor-name").value, email: $("doctor-email").value });
    e.target.reset();
    await loadDoctors();
    $("admin-message").textContent = `${doctor.name} approved. Send them their doctor ID privately: ${doctor.doctor_id}`;
  });
});

$("admin-logout").addEventListener("click", () => run(async () => {
  try {
    await call("/logout", {});
  } finally {
    sessionStorage.removeItem("adminToken");
    show(false);
  }
}));

if (getToken()) run(loadDoctors);
