const voiceButton = document.querySelector("#voice-name");
const voiceStatus = document.querySelector("#voice-status");
const nameInput = document.querySelector("#item-name");

const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;

if (!voiceButton || !voiceStatus || !nameInput) {
  // No-op.
} else if (!SpeechRecognition) {
  voiceButton.hidden = true;
  voiceStatus.textContent = "Built-in voice dictation is not available in this browser.";
} else {
  const recognition = new SpeechRecognition();
  recognition.continuous = false;
  recognition.interimResults = false;

  voiceButton.addEventListener("click", () => {
    recognition.start();
  });

  recognition.addEventListener("start", () => {
    voiceStatus.textContent = "Listening...";
    voiceButton.textContent = "Listening...";
  });

  recognition.addEventListener("result", (event) => {
    nameInput.value = event.results[0][0].transcript;
  });

  recognition.addEventListener("end", () => {
    voiceStatus.textContent = "";
    voiceButton.textContent = "Dictate";
  });

  recognition.addEventListener("error", (event) => {
    voiceStatus.textContent = `Voice input unavailable: ${event.error}`;
    voiceButton.textContent = "Dictate";
  });
}
