
// Server address. Empty on the website (same server); the phone app sets it at build
// time in config.js, or asks for it on first launch.
const isNative = !!window.Capacitor?.isNativePlatform?.();
let apiBase = window.HEALTHAI_API_BASE || localStorage.getItem("apiBase") || "";

function askForServer() {
  const answer = prompt("Enter your HealthAI server address (https://...)", "https://");
  try {
    const url = new URL(answer);
    if (url.protocol !== "https:") throw new Error("not https");
    apiBase = url.origin;
    localStorage.setItem("apiBase", apiBase);
  } catch {
    throw new Error("A valid https:// server address is needed to continue.");
  }
}

function api(path, options = {}) {
  if (isNative && !apiBase) askForServer();
  const headers = { ...options.headers };
  const token = localStorage.getItem("userToken");
  if (token) headers.Authorization = `Bearer ${token}`;
  if (options.body) headers["Content-Type"] = "application/json";
  return fetch(apiBase + path, { ...options, headers });
}

// Anything from the server goes through this before being placed in HTML.
function esc(value) {
  const div = document.createElement("div");
  div.textContent = value ?? "";
  return div.innerHTML.replace(/"/g, "&quot;");
}

// Records from the first version stored 1 / 0 instead of a level name.
function riskLevel(prediction) {
  if (typeof prediction === "string") return prediction;
  return prediction === 1 ? "high" : "low";
}
const riskTitle = (level) => level.charAt(0).toUpperCase() + level.slice(1) + " Risk";
const riskClass = (level) =>
  level === "low" ? "low-risk" : level === "medium" ? "medium-risk" : "high-risk";

// Chart variables at the top
let riskChart = null;
let doctorChart = null;

document.addEventListener("DOMContentLoaded", function () {
  
  // DOM Elements
  const roleSelection = document.getElementById("role-selection");
  const loginForm = document.getElementById("login-form");
  const registerRoleSelection = document.getElementById("register-role-selection");
  const registerPatientForm = document.getElementById("register-patient-form");
  const registerDoctorForm = document.getElementById("register-doctor-form");
  const userDashboard = document.getElementById("user-dashboard");
  const doctorDashboard = document.getElementById("doctor-dashboard");
  const selectUserBtn = document.getElementById("select-user");
  const selectDoctorBtn = document.getElementById("select-doctor");
  const showRegisterBtn = document.getElementById("show-register");
  const registerShowLoginBtns = document.querySelectorAll("#register-show-login");
  const loginWorkIdField = document.getElementById("login-workid-field");
  const predictForm = document.getElementById("predict-form");
  const resultContainer = document.getElementById("result");
  const suggestionBox = document.getElementById("suggestion");
  const userLogsContainer = document.getElementById("user-logs");
  const userLogoutBtn = document.getElementById("user-logout");
  const doctorLogoutBtn = document.getElementById("doctor-logout");
  const recordsList = document.getElementById("records-list");
  const totalPatientsEl = document.getElementById("total-patients");
  const highRiskCasesEl = document.getElementById("high-risk-cases");
  const downloadCSV = document.getElementById("download-csv");
  const downloadPDF = document.getElementById("download-pdf");

  // App State
  let currentRole = null;
  let currentEmail = null;

  // Debug element existence

  // Event Listeners
  function showLogin(role) {
    currentRole = role;
    const isDoctor = role === "doctor";
    roleSelection.style.display = "none";
    loginForm.style.display = "block";
    document.getElementById("login-workid").required = isDoctor;
    loginWorkIdField.style.display = isDoctor ? "block" : "none";
  }
  selectUserBtn.addEventListener("click", () => showLogin("user"));
  selectDoctorBtn.addEventListener("click", () => showLogin("doctor"));
  document.getElementById("login-back").addEventListener("click", (e) => {
    e.preventDefault();
    loginForm.style.display = "none";
    roleSelection.style.display = "block";
  });

  // Show register role selection when "Register here" is clicked
  showRegisterBtn.addEventListener("click", (e) => {
    e.preventDefault();
    loginForm.style.display = "none";
    registerRoleSelection.style.display = "block";
  });

  // Register Role Selection
  document.getElementById("register-select-user").addEventListener("click", () => {
    currentRole = "user";
    registerRoleSelection.style.display = "none";
    registerPatientForm.style.display = "block";
  });

  document.getElementById("register-select-doctor").addEventListener("click", () => {
    currentRole = "doctor";
    registerRoleSelection.style.display = "none";
    registerDoctorForm.style.display = "block";
  });

  // Register Patient
  document.getElementById("register-patient-form-data").addEventListener("submit", async (e) => {
    e.preventDefault();
    const email = document.getElementById("register-patient-email").value;
    const password = document.getElementById("register-patient-password").value;

    const submitBtn = e.target.querySelector("button[type='submit']");
    submitBtn.disabled = true;
    submitBtn.querySelector("span").textContent = "Registering...";

    try {
      const res = await api("/register", {
        method: "POST",
        body: JSON.stringify({ 
          email, 
          password, 
          role: "user"
        }),
      });
      const data = await res.json();
      alert(data.message);
      if (data.status === "success") {
        registerPatientForm.style.display = "none";
        showLogin("user");
        e.target.reset();
      }
    } catch (error) {
      console.error("Registration error:", error);
      alert("Registration failed. Please try again.");
    } finally {
      submitBtn.disabled = false;
      submitBtn.querySelector("span").textContent = "Register";
    }
  });

  // Register Doctor
  document.getElementById("register-doctor-form-data").addEventListener("submit", async (e) => {
    e.preventDefault();
    const email = document.getElementById("register-doctor-email").value;
    const password = document.getElementById("register-doctor-password").value;
    const workId = document.getElementById("register-doctor-workid").value;

    const submitBtn = e.target.querySelector("button[type='submit']");
    submitBtn.disabled = true;
    submitBtn.querySelector("span").textContent = "Registering...";

    try {
      const res = await api("/register", {
        method: "POST",
        body: JSON.stringify({ 
          email, 
          password, 
          role: "doctor",
          doctorId: workId
        }),
      });
      const data = await res.json();
      alert(data.message);
      if (data.status === "success") {
        // Reset forms and show doctor login
        e.target.reset();
        document.getElementById("register-doctor-form").style.display = "none";
        document.getElementById("login-form").style.display = "block";
        showLogin("doctor");
      }
    } catch (error) {
      console.error("Registration error:", error);
      alert("Registration failed. Please try again.");
    } finally {
      submitBtn.disabled = false;
      submitBtn.querySelector("span").textContent = "Register";
    }
  });

  // Toggle back to login from register forms
  registerShowLoginBtns.forEach(btn => {
    btn.addEventListener("click", (e) => {
      e.preventDefault();
      registerRoleSelection.style.display = "none";
      registerPatientForm.style.display = "none";
      registerDoctorForm.style.display = "none";
      showLogin(currentRole || "user");
    });
  });

  // Fix the login form submission handler
document.getElementById("login-form-data").addEventListener("submit", async (e) => {
  e.preventDefault();

  const email = document.getElementById("login-email").value;
  const password = document.getElementById("login-password").value;
  
  // Only get workId if it's a doctor login and the field is visible
  const workId = currentRole === "doctor" ? document.getElementById("login-workid").value : null;

  const submitBtn = e.target.querySelector("button[type='submit']");
  submitBtn.disabled = true;
  submitBtn.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Logging in...';

  try {
    // Debug point
    
    const requestBody = {
      email,
      password,
      role: currentRole
    };
    
    // Only add workId for doctor role
    if (currentRole === "doctor") {
      requestBody.doctorId = workId;
    }
    
    const response = await api("/login", {
      method: "POST",
      body: JSON.stringify(requestBody),
    });
    const data = await response.json();

    if (data.status === "success") {
      // Store user information
      currentRole = data.role;
      currentEmail = data.email;
      
      // Stay logged in between launches
      localStorage.setItem('userToken', data.token);
      localStorage.setItem('userRole', currentRole);
      localStorage.setItem('userEmail', currentEmail);

      showDashboard();
    } else {
      console.error("Login failed:", data.message);
      alert(data.message || "Login failed");
    }
  } catch (error) {
    console.error("Login error:", error);
    alert("Login failed. Please try again. Error: " + error.message);
  } finally {
    submitBtn.disabled = false;
    submitBtn.innerHTML = '<span>Login</span><i class="fas fa-arrow-right"></i>';
  }
});

  function showDashboard() {
    [roleSelection, loginForm, registerRoleSelection, registerPatientForm, registerDoctorForm]
      .forEach(section => { section.style.display = "none"; });
    const isDoctor = currentRole === "doctor";
    userDashboard.style.display = isDoctor ? "none" : "block";
    doctorDashboard.style.display = isDoctor ? "block" : "none";
    if (isDoctor) {
      loadDoctorData();
    } else {
      predictForm.reset();
      resultContainer.style.display = "none";
      loadUserLogs();
    }
  }

  // Logout
  function logout() {
    if (localStorage.getItem("userToken")) api("/logout", { method: "POST" }).catch(() => {});
    ["userToken", "userRole", "userEmail"].forEach(key => localStorage.removeItem(key));
    // Clear health data so the next person on this device cannot see it
    userLogsContainer.innerHTML = "";
    recordsList.innerHTML = "";
    searchInput.value = "";
    currentRole = null;
    currentEmail = null;
    
    // Hide all sections
    userDashboard.style.display = "none";
    doctorDashboard.style.display = "none";
    loginForm.style.display = "none";
    registerRoleSelection.style.display = "none";
    registerPatientForm.style.display = "none";
    registerDoctorForm.style.display = "none";
    
    // Show role selection
    roleSelection.style.display = "block";
    
    // Reset forms
    predictForm.reset();
    document.getElementById("login-form-data").reset();
    document.getElementById("register-patient-form-data").reset();
    document.getElementById("register-doctor-form-data").reset();
    
    // Hide work ID field
    loginWorkIdField.style.display = "none";
    
    resultContainer.style.display = "none";
  }

  userLogoutBtn.addEventListener("click", logout);
  doctorLogoutBtn.addEventListener("click", logout);

  document.getElementById("delete-account").addEventListener("click", async () => {
    if (!confirm("Permanently delete your account and all your records?")) return;
    try {
      const res = await api("/account", { method: "DELETE" });
      const data = await res.json();
      if (!res.ok) throw new Error(data.message);
      localStorage.removeItem("userToken");
      alert(data.message);
      logout();
    } catch (error) {
      alert(error.message || "Could not delete the account. Please try again.");
    }
  });

  // Predict
  predictForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    
    // Get all form values
    const formData = {
      age: document.getElementById("age").value,
      gender: document.getElementById("gender").value,
      is_pregnant: document.getElementById("is_pregnant") ? document.getElementById("is_pregnant").value : 0,
      height: document.getElementById("height").value || 0,
      weight: document.getElementById("weight").value || 0,
      bmi: document.getElementById("bmi").value || 0,
      glucose: document.getElementById("glucose").value,
      blood_pressure: document.getElementById("blood_pressure").value,
      family_history: document.getElementById("family_history").value
    };

    // Validate required fields
    if (!formData.age || !formData.glucose || !formData.blood_pressure || !formData.family_history || !formData.gender) {
      alert("Please fill in all required fields");
      return;
    }

    const submitBtn = e.target.querySelector("button[type='submit']");
    submitBtn.disabled = true;
    submitBtn.textContent = "Analyzing...";

    try {
      const res = await api("/predict", {
        method: "POST",
        body: JSON.stringify({
          ...formData
        }),
      });

      const data = await res.json();
      
      if (!res.ok) {
        throw new Error(data.message || "Prediction failed");
      }

      if (data.status === "success") {
        updateRiskChart(data.risk_score, data.prediction);
        showSuggestion(data.prediction, data.suggestion);
        loadUserLogs();
        document.getElementById("result").style.display = "block";
      } else {
        alert(data.message || "Prediction failed");
      }
    } catch (error) {
      console.error("Prediction error:", error);
      alert(error.message || "Prediction failed. Please try again.");
    } finally {
      submitBtn.disabled = false;
      submitBtn.textContent = "Check Risk";
    }
  });

  // Download Reports
  downloadCSV?.addEventListener("click", () => downloadReport("csv"));
  downloadPDF?.addEventListener("click", () => downloadReport("pdf"));

  async function loadUserLogs() {
    try {
      const res = await api(`/logs`);
      if (res.status === 401) return logout();
      const data = await res.json();

      if (data.status === "success" && data.logs.length > 0) {
        userLogsContainer.innerHTML = "<h3>Your History</h3>";
        data.logs.forEach(log => {
          const level = riskLevel(log.prediction);
          userLogsContainer.innerHTML += `
            <div class="log-entry">
              <p><strong>Date:</strong> ${new Date(log.timestamp).toLocaleString()}</p>
              <p class="${riskClass(level)}">
                <strong>Result:</strong> ${esc(riskTitle(level))}
              </p>
            </div>
          `;
        });
      }
    } catch (error) {
      console.error("Failed to load logs:", error);
    }
  }

  let recordsPage = 1;
  const loadMoreBtn = document.getElementById("load-more");
  const searchInput = document.getElementById("record-search");
  loadMoreBtn.addEventListener("click", () => loadRecords(recordsPage + 1));
  document.getElementById("record-search-form").addEventListener("submit", (e) => {
    e.preventDefault();
    loadRecords(1);
  });

  async function loadRecords(page) {
    try {
      const query = new URLSearchParams({ page, q: searchInput.value });
      const res = await api(`/all-records?${query}`);
      if (res.status === 401) return logout();
      const data = await res.json();
      if (!res.ok) throw new Error(data.message);

      recordsPage = page;
      loadMoreBtn.style.display = data.has_more ? "block" : "none";
      if (page === 1) recordsList.innerHTML = data.records.length ? "" : "<p>No records found.</p>";
      recordsList.insertAdjacentHTML("beforeend", data.records.map(record => {
        const level = riskLevel(record.prediction);
        return `
            <div class="record-item">
              <p><strong>Patient:</strong> ${esc(record.email)}</p>
              <p><strong>Date:</strong> ${new Date(record.timestamp).toLocaleString()}</p>
              <p class="${riskClass(level)}">
                <strong>Risk:</strong> ${esc(riskTitle(level))}
              </p>
              <p><strong>Glucose:</strong> ${esc(record.glucose)} mg/dL</p>
              <p><strong>BMI:</strong> ${esc(record.bmi)}</p>
            </div>`;
      }).join(""));
    } catch (error) {
      console.error("Failed to load records:", error);
      alert("Could not load patient records. Please try again.");
    }
  }

  async function loadDoctorData() {
    loadRecords(1);
    try {
      // Load summary stats
      const summaryRes = await api(`/admin-summary`);
      if (summaryRes.status === 401) return logout();
      const summaryData = await summaryRes.json();

      if (summaryData.status === "success") {
        totalPatientsEl.textContent = summaryData.summary.total_users;
        highRiskCasesEl.textContent = summaryData.summary.high_risk_cases;
        updateDoctorChart(summaryData.summary);
      }
    } catch (error) {
      console.error("Failed to load doctor data:", error);
    }
  }

  async function downloadReport(type) {
    const btn = type === 'csv' ? downloadCSV : downloadPDF;
    const originalContent = btn.innerHTML;
    try {
      btn.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Generating...';
      btn.disabled = true;

      const response = await api(`/download?type=${type}`);
      
      if (!response.ok) {
        const error = await response.json();
        throw new Error(error.message || 'Failed to generate report');
      }

      const blob = await response.blob();
      if (isNative) return await shareReport(blob, type);
      const url = window.URL.createObjectURL(blob);
      
      const a = document.createElement('a');
      a.href = url;
      a.download = `diabetes_records.${type}`;
      document.body.appendChild(a);
      a.click();
      
      window.URL.revokeObjectURL(url);
      document.body.removeChild(a);

    } catch (error) {
      console.error('Download error:', error);
      alert(`Download failed: ${error.message}`);
    } finally {
      btn.innerHTML = originalContent;
      btn.disabled = false;
    }
  }

  // Android's WebView ignores blob downloads, so hand the file to the share sheet instead.
  async function shareReport(blob, type) {
    const { Filesystem, Share } = window.Capacitor.Plugins;
    const data = await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result.split(",")[1]);
      reader.onerror = reject;
      reader.readAsDataURL(blob);
    });
    const { uri } = await Filesystem.writeFile({
      path: `diabetes_records.${type}`, data, directory: "CACHE",
    });
    await Share.share({ title: "Diabetes records", files: [uri] });
  }

  function updateRiskChart(riskScore, riskLevel) {
    try {
      let colors = [];
      if (riskLevel === "very high") {
        colors = ['#d32f2f', '#e0e0e0'];
      } else if (riskLevel === "high") {
        colors = ['#ffa000', '#e0e0e0'];
      } else if (riskLevel === "medium") {
        colors = ['#ffc107', '#e0e0e0'];
      } else {
        colors = ['#388e3c', '#e0e0e0'];
      }

      if (riskChart) {
        riskChart.destroy();
      }

      const ctx = document.getElementById('riskChart').getContext('2d');
      riskChart = new Chart(ctx, {
        type: 'doughnut',
        data: {
          labels: ['Risk', 'Remaining'],
          datasets: [{
            data: [riskScore, 100-riskScore],
            backgroundColor: colors,
            borderWidth: 0
          }]
        },
        options: {
          cutout: '70%',
          plugins: {
            legend: {
              display: false
            },
            tooltip: {
              callbacks: {
                label: function(context) {
                  return `${context.label}: ${context.raw}%`;
                }
              }
            }
          },
          animation: {
            animateScale: true,
            animateRotate: true
          }
        }
      });
    } catch (error) {
      console.error("Risk chart update error:", error);
    }
  }

  function updateDoctorChart(summary) {
    try {
      // Built only once the dashboard is visible: a chart created while hidden stays blank
      if (doctorChart) doctorChart.destroy();
      const ctx = document.getElementById('doctorChart').getContext('2d');
      doctorChart = new Chart(ctx, {
        type: 'doughnut',
        data: {
          labels: ['Low / Medium Risk', 'High Risk'],
          datasets: [{
            data: [summary.other_cases, summary.high_risk_cases],
            backgroundColor: ['#388e3c', '#d32f2f'],
            borderWidth: 0
          }]
        },
        options: {
          cutout: '60%',
          plugins: {
            legend: { position: 'bottom' },
            title: { display: true, text: 'Patient Risk Distribution', font: { size: 16 } }
          }
        }
      });
    } catch (error) {
      console.error("Doctor chart update error:", error);
    }
  }

  function showSuggestion(prediction, suggestion) {
    try {
      suggestionBox.innerHTML = `
        <h4 class="${riskClass(prediction)}">${esc(riskTitle(prediction))}</h4>
        <p>${esc(suggestion)}</p>
        ${prediction === "very high" || prediction === "high" ? `
          <ul class="suggestion-list">
            <li><i class="fas fa-utensils"></i> Reduce sugar and refined carbs intake</li>
            <li><i class="fas fa-dumbbell"></i> Exercise regularly (30 mins/day)</li>
            <li><i class="fas fa-weight"></i> Maintain healthy weight</li>
            <li><i class="fas fa-user-md"></i> Consult your doctor for regular checkups</li>
          </ul>
        ` : `
${prediction === "low" ? "<p>Keep maintaining your healthy lifestyle!</p>" : ""}
        `}
        <p class="hint-text">This is a screening guide, not a medical diagnosis. Please see a health professional about any concern.</p>
      `;
    } catch (error) {
      console.error("Suggestion display error:", error);
    }
  }

  // Show/hide pregnancy field based on gender
  document.getElementById('gender')?.addEventListener('change', function() {
    const pregnancyField = document.getElementById('pregnancy-field');
    if (pregnancyField) {
      pregnancyField.style.display = this.value === 'female' ? 'block' : 'none';
    }
  });

  // Add medical standard placeholders
  const medicalStandards = {
    bmi: "Normal: 18.5-24.9 | Overweight: 25-29.9 | Obese: ≥30",
    glucose: "Normal: <100 mg/dL | Prediabetic: 100-125 | Diabetic: ≥126",
    blood_pressure: "Normal: <120/80 | Elevated: 120-129/<80 | High: ≥130/80"
  };

  // Set placeholders on focus
  Object.keys(medicalStandards).forEach(id => {
    const field = document.getElementById(id);
    if (field) {
      field.addEventListener('focus', () => {
        field.placeholder = medicalStandards[id];
        field.style.borderColor = '#1976d2';
      });
      field.addEventListener('blur', () => {
        field.style.borderColor = '';
      });
    }
  });

  // Calculate BMI if height/weight provided
  function calculateBMI() {
    const height = parseFloat(document.getElementById('height')?.value) / 100;
    const weight = parseFloat(document.getElementById('weight')?.value);
    
    if (height && weight) {
      const bmi = weight / (height * height);
      const bmiField = document.getElementById('bmi');
      if (bmiField) {
        bmiField.value = bmi.toFixed(1);
        updateBMIGuidance();
      }
    }
  }

  // Update BMI guidance based on age
  function updateBMIGuidance() {
    const age = parseInt(document.getElementById('age')?.value);
    const bmiField = document.getElementById('bmi');
    
    if (age && bmiField) {
      let normalRange;
      if (age < 18) {
        normalRange = "BMI ranges for children are age-specific";
      } else if (age < 65) {
        normalRange = "Normal: 18.5-24.9 | Overweight: 25-29.9 | Obese: ≥30";
      } else {
        normalRange = "Normal: 23-27 (slightly higher for seniors)";
      }
      bmiField.placeholder = `For age ${age}: ${normalRange}`;
    }
  }

  // Event listeners
  document.getElementById('height')?.addEventListener('input', calculateBMI);
  document.getElementById('weight')?.addEventListener('input', calculateBMI);
  document.getElementById('age')?.addEventListener('input', updateBMIGuidance);
  
  const genderField = document.getElementById('gender');
  const pregnancyField = document.getElementById('pregnancy-field');
  
  if (genderField && pregnancyField) {
    genderField.addEventListener('change', function() {
      pregnancyField.style.display = this.value === 'female' ? 'block' : 'none';
    });
  }

  // Stay logged in between launches; an expired session falls back to the welcome screen
  if (localStorage.getItem("userToken")) {
    currentRole = localStorage.getItem("userRole");
    showDashboard();
  }

  if (!isNative && "serviceWorker" in navigator) navigator.serviceWorker.register("sw.js");
});
