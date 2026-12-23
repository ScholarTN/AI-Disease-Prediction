// Copies the web app into www/ and points it at the deployed server.
// API_BASE=https://your-app.onrender.com npm run sync
const fs = require("fs");
const path = require("path");

const base = (process.env.API_BASE || "").trim().replace(/\/+$/, "");
if (base && !/^https:\/\/[^/]+$/.test(base)) {
  throw new Error("API_BASE must look like https://your-app.onrender.com");
}
const www = path.join(__dirname, "www");
fs.rmSync(www, { recursive: true, force: true });
fs.cpSync(path.join(__dirname, "../Disease-Prediction-AI/frontend"), www, { recursive: true });
// The owner page is only for the website.
for (const file of ["admin.html", "admin.js"]) fs.rmSync(path.join(www, file));
fs.writeFileSync(path.join(www, "config.js"), `window.HEALTHAI_API_BASE = ${JSON.stringify(base)};\n`);
console.log(base ? `App will use ${base}` : "No API_BASE: the app will ask for the server address on first launch");
