(function () {
  "use strict";
  var form = document.getElementById("start");
  var callBtn = document.getElementById("call");
  var hangBtn = document.getElementById("hangup");
  var status = document.getElementById("status");
  var device = null, call = null;

  var REASONS = {
    wrong: "That code is not right.",
    locked: "Too many wrong codes. Try again in an hour.",
    busy: "You have made a few calls already. Try again in an hour.",
    day: "The demo has taken all its calls for today. Try again tomorrow.",
    off: "Browser calling is not open yet."
  };

  function say(text) { status.textContent = text; }
  function idle() { form.hidden = false; hangBtn.hidden = true; callBtn.disabled = false; call = null; }

  form.addEventListener("submit", function (e) {
    e.preventDefault();
    callBtn.disabled = true;
    say("Connecting...");
    fetch("/call/token", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ code: document.getElementById("code").value })
    }).then(function (r) {
      return r.json().then(function (body) { return { ok: r.ok, body: body }; });
    }).then(function (res) {
      if (!res.ok) { say(REASONS[res.body.reason] || "Could not start the call."); idle(); return; }
      if (device) { device.destroy(); }
      device = new Twilio.Device(res.body.token, { closeProtection: true });
      return device.connect().then(function (c) {
        call = c;
        form.hidden = true; hangBtn.hidden = false;
        say("Ringing...");
        c.on("accept", function () { say("Connected. Speak normally."); });
        c.on("disconnect", function () { say("Call ended."); idle(); });
        c.on("cancel", function () { say("Call ended."); idle(); });
        c.on("error", function () { say("The call dropped."); idle(); });
      });
    }).catch(function () { say("Could not start the call. Check the microphone permission."); idle(); });
  });

  hangBtn.addEventListener("click", function () { if (call) { call.disconnect(); } });
})();
