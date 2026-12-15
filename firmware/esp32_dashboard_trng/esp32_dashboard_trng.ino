/*
 * ESP32 physical-noise TRNG firmware for Quantum-AI-Defense-Dashboard.
 *
 * Dashboard serial contract (app.py):
 *   - 115200 baud
 *   - one ASCII decimal byte (0..255) followed by '\n'
 *   - the board begins streaming automatically; it sends no banner or logs
 *
 * This sketch samples an analogue physical-noise source, removes first-order
 * bias with Von Neumann extraction, applies simple online health tests, then
 * SHA-256 conditions 64 physical bytes into 32 output bytes.  It deliberately
 * stops emitting bytes after a health-test failure: a failed physical source
 * must not be silently replaced with pseudo-random data.
 *
 * IMPORTANT HARDWARE NOTES
 *   - The ESP32 ADC pin must never see a voltage outside 0..3.3 V.
 *   - A Zener/noise source needs a current-limiting resistor and a common GND.
 *   - This is an engineering demonstration, not a certified TRNG design.
 *     Entropy claims require measurement of the assembled circuit.
 */

#include <Arduino.h>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include "sha256_conditioner.h"

// ---------------------------------------------------------------------------
// Board configuration — change these four values to match the actual circuit.
// GPIO 34 is ADC1 on the original ESP32 and is input-only.
// ---------------------------------------------------------------------------
static constexpr uint8_t NOISE_ADC_PIN = 34;
static constexpr int8_t BIAS_ENABLE_PIN = 25;  // Set to -1 if no bias-enable FET exists.
static constexpr uint8_t OLED_SDA_PIN = 21;
static constexpr uint8_t OLED_SCL_PIN = 22;
static constexpr uint8_t OLED_I2C_ADDRESS = 0x3C;

static constexpr uint32_t SERIAL_BAUD = 115200;
static constexpr uint16_t OLED_WIDTH = 128;
static constexpr uint16_t OLED_HEIGHT = 64;
static constexpr uint32_t OLED_UPDATE_MS = 80;
static constexpr uint32_t OUTPUT_INTERVAL_MS = 4;  // At most 250 dashboard samples/second.

// NIST-inspired conservative online checks over raw comparator bits.
static constexpr uint16_t HEALTH_WINDOW_BITS = 512;
static constexpr uint16_t HEALTH_MIN_ONES = 128;
static constexpr uint16_t HEALTH_MAX_ONES = 384;
static constexpr uint8_t REPETITION_CUTOFF = 34;

// SHA-256 conditions 64 Von-Neumann-extracted physical bytes into 32 bytes.
static constexpr size_t CONDITIONING_INPUT_BYTES = 64;
static constexpr size_t CONDITIONING_OUTPUT_BYTES = 32;

Adafruit_SSD1306 display(OLED_WIDTH, OLED_HEIGHT, &Wire, -1);
bool oledAvailable = false;

// The display uses deviations from a slowly moving DC baseline. Its scale is
// recalculated from measured variance, so changes in room conditions do not
// make the waveform appear clipped or falsely flat.
float dcBaseline = 2048.0f;
float varianceEma = 1.0f;
static constexpr float BASELINE_ALPHA = 0.003f;
static constexpr float VARIANCE_ALPHA = 0.03f;
int16_t waveform[OLED_WIDTH] = {};
uint8_t waveformHead = 0;

// Entropy extraction state.
uint8_t pendingVonNeumannBit = 2;  // 2 is a sentinel: no first bit yet.
uint8_t byteAccumulator = 0;
uint8_t bitsInAccumulator = 0;
uint8_t conditioningInput[CONDITIONING_INPUT_BYTES];
size_t conditioningInputLength = 0;
uint8_t conditionedOutput[CONDITIONING_OUTPUT_BYTES];
size_t conditionedOutputIndex = CONDITIONING_OUTPUT_BYTES;

// Health-test state.
bool healthOk = true;
uint8_t lastRawBit = 2;
uint8_t repeatedRawBits = 0;
uint16_t healthWindowBits = 0;
uint16_t healthWindowOnes = 0;
uint32_t rawBitsSeen = 0;
uint32_t bytesEmitted = 0;
uint32_t vonNeumannDiscarded = 0;

String commandLine;

void failHealthCheck() {
  healthOk = false;
}

// Use a single ADC conversion for entropy. Averaging would smooth away the
// high-frequency component that this source relies on.
int readNoiseSample() {
  const int sample = analogRead(NOISE_ADC_PIN);

  const float deviation = static_cast<float>(sample) - dcBaseline;
  dcBaseline += BASELINE_ALPHA * deviation;
  varianceEma += VARIANCE_ALPHA * ((deviation * deviation) - varianceEma);

  waveform[waveformHead] = static_cast<int16_t>(constrain(
      static_cast<int>(deviation), -32768, 32767));
  waveformHead = (waveformHead + 1) % OLED_WIDTH;
  return sample;
}

bool observeRawBit(uint8_t rawBit) {
  rawBitsSeen++;

  if (lastRawBit == rawBit) {
    repeatedRawBits++;
  } else {
    lastRawBit = rawBit;
    repeatedRawBits = 1;
  }
  if (repeatedRawBits >= REPETITION_CUTOFF) {
    failHealthCheck();
    return false;
  }

  healthWindowBits++;
  healthWindowOnes += rawBit;
  if (healthWindowBits == HEALTH_WINDOW_BITS) {
    if (healthWindowOnes < HEALTH_MIN_ONES || healthWindowOnes > HEALTH_MAX_ONES) {
      failHealthCheck();
      return false;
    }
    healthWindowBits = 0;
    healthWindowOnes = 0;
  }
  return true;
}

// Returns a debiased physical bit, or -1 when a Von Neumann pair is discarded.
int nextDebiasedBit() {
  const int sample = readNoiseSample();
  const float deviation = static_cast<float>(sample) - dcBaseline;

  // A comparator around the adaptive baseline tolerates DC drift. At the exact
  // crossing, retain the ADC LSB rather than creating a fixed, deterministic bit.
  const uint8_t rawBit = (deviation == 0.0f)
      ? static_cast<uint8_t>(sample & 0x01)
      : static_cast<uint8_t>(deviation > 0.0f);

  if (!observeRawBit(rawBit)) {
    return -1;
  }

  if (pendingVonNeumannBit == 2) {
    pendingVonNeumannBit = rawBit;
    return -1;
  }

  const uint8_t first = pendingVonNeumannBit;
  pendingVonNeumannBit = 2;
  if (first == rawBit) {
    vonNeumannDiscarded++;
    return -1;
  }

  // 01 -> 0, 10 -> 1. Either convention is valid as long as it is consistent.
  return first;
}

// Small self-contained SHA-256 implementation.  Keeping the conditioner here
// avoids a dependency on mbedTLS headers, which some Arduino ESP32 packages do
// not expose to sketches even though the platform uses mbedTLS internally.
static inline uint32_t rotateRight(uint32_t value, uint8_t count) {
  return (value >> count) | (value << (32 - count));
}

void sha256Transform(Sha256Context &ctx, const uint8_t block[64]) {
  static const uint32_t k[64] = {
      0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1,
      0x923f82a4, 0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3,
      0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786,
      0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
      0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147,
      0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13,
      0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b,
      0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
      0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a,
      0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208,
      0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
  };
  uint32_t w[64];
  for (uint8_t i = 0; i < 16; ++i) {
    const uint8_t j = i * 4;
    w[i] = (static_cast<uint32_t>(block[j]) << 24) |
           (static_cast<uint32_t>(block[j + 1]) << 16) |
           (static_cast<uint32_t>(block[j + 2]) << 8) |
           static_cast<uint32_t>(block[j + 3]);
  }
  for (uint8_t i = 16; i < 64; ++i) {
    const uint32_t s0 = rotateRight(w[i - 15], 7) ^ rotateRight(w[i - 15], 18) ^ (w[i - 15] >> 3);
    const uint32_t s1 = rotateRight(w[i - 2], 17) ^ rotateRight(w[i - 2], 19) ^ (w[i - 2] >> 10);
    w[i] = w[i - 16] + s0 + w[i - 7] + s1;
  }

  uint32_t a = ctx.state[0];
  uint32_t b = ctx.state[1];
  uint32_t c = ctx.state[2];
  uint32_t d = ctx.state[3];
  uint32_t e = ctx.state[4];
  uint32_t f = ctx.state[5];
  uint32_t g = ctx.state[6];
  uint32_t h = ctx.state[7];
  for (uint8_t i = 0; i < 64; ++i) {
    const uint32_t s1 = rotateRight(e, 6) ^ rotateRight(e, 11) ^ rotateRight(e, 25);
    const uint32_t choice = (e & f) ^ ((~e) & g);
    const uint32_t temp1 = h + s1 + choice + k[i] + w[i];
    const uint32_t s0 = rotateRight(a, 2) ^ rotateRight(a, 13) ^ rotateRight(a, 22);
    const uint32_t majority = (a & b) ^ (a & c) ^ (b & c);
    const uint32_t temp2 = s0 + majority;
    h = g;
    g = f;
    f = e;
    e = d + temp1;
    d = c;
    c = b;
    b = a;
    a = temp1 + temp2;
  }
  ctx.state[0] += a;
  ctx.state[1] += b;
  ctx.state[2] += c;
  ctx.state[3] += d;
  ctx.state[4] += e;
  ctx.state[5] += f;
  ctx.state[6] += g;
  ctx.state[7] += h;
}

void sha256Init(Sha256Context &ctx) {
  const uint32_t initialState[8] = {
      0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
      0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19,
  };
  memcpy(ctx.state, initialState, sizeof(initialState));
  ctx.processedBits = 0;
  ctx.blockLength = 0;
}

void sha256Update(Sha256Context &ctx, const uint8_t *input, size_t length) {
  while (length-- > 0) {
    ctx.block[ctx.blockLength++] = *input++;
    if (ctx.blockLength == sizeof(ctx.block)) {
      sha256Transform(ctx, ctx.block);
      ctx.processedBits += 512;
      ctx.blockLength = 0;
    }
  }
}

void sha256Final(Sha256Context &ctx, uint8_t output[32]) {
  const uint64_t totalBits = ctx.processedBits + (ctx.blockLength * 8);
  ctx.block[ctx.blockLength++] = 0x80;
  if (ctx.blockLength > 56) {
    while (ctx.blockLength < 64) ctx.block[ctx.blockLength++] = 0;
    sha256Transform(ctx, ctx.block);
    ctx.blockLength = 0;
  }
  while (ctx.blockLength < 56) ctx.block[ctx.blockLength++] = 0;
  for (uint8_t i = 0; i < 8; ++i) {
    ctx.block[63 - i] = static_cast<uint8_t>(totalBits >> (8 * i));
  }
  sha256Transform(ctx, ctx.block);
  for (uint8_t i = 0; i < 8; ++i) {
    output[i * 4] = static_cast<uint8_t>(ctx.state[i] >> 24);
    output[i * 4 + 1] = static_cast<uint8_t>(ctx.state[i] >> 16);
    output[i * 4 + 2] = static_cast<uint8_t>(ctx.state[i] >> 8);
    output[i * 4 + 3] = static_cast<uint8_t>(ctx.state[i]);
  }
}

bool sha256Condition(const uint8_t *input, size_t length, uint8_t output[32]) {
  Sha256Context ctx;
  sha256Init(ctx);
  sha256Update(ctx, input, length);
  sha256Final(ctx, output);
  return true;
}

void serviceEntropy() {
  if (!healthOk) {
    return;
  }

  // Bounded work per loop keeps the serial receiver and OLED responsive.
  for (uint8_t attempt = 0; attempt < 24 && healthOk; ++attempt) {
    const int bit = nextDebiasedBit();
    if (bit < 0) {
      continue;
    }

    byteAccumulator = static_cast<uint8_t>((byteAccumulator << 1) | bit);
    bitsInAccumulator++;
    if (bitsInAccumulator != 8) {
      continue;
    }

    conditioningInput[conditioningInputLength++] = byteAccumulator;
    byteAccumulator = 0;
    bitsInAccumulator = 0;

    if (conditioningInputLength == CONDITIONING_INPUT_BYTES) {
      if (!sha256Condition(conditioningInput, conditioningInputLength, conditionedOutput)) {
        failHealthCheck();
        return;
      }
      conditioningInputLength = 0;
      conditionedOutputIndex = 0;
    }
  }
}

void streamDashboardSample() {
  static uint32_t lastOutputAt = 0;
  if (!healthOk || conditionedOutputIndex >= CONDITIONING_OUTPUT_BYTES) {
    return;
  }
  if (millis() - lastOutputAt < OUTPUT_INTERVAL_MS) {
    return;
  }

  lastOutputAt = millis();
  // This exact text protocol is required by EntropyManager.get_entropy_stream()
  // and EntropyManager.get_key() in the Python dashboard.
  Serial.println(static_cast<unsigned int>(conditionedOutput[conditionedOutputIndex++]));
  bytesEmitted++;
}

void resetEntropyState() {
  healthOk = true;
  pendingVonNeumannBit = 2;
  byteAccumulator = 0;
  bitsInAccumulator = 0;
  conditioningInputLength = 0;
  conditionedOutputIndex = CONDITIONING_OUTPUT_BYTES;
  lastRawBit = 2;
  repeatedRawBits = 0;
  healthWindowBits = 0;
  healthWindowOnes = 0;
}

void handleCommands() {
  while (Serial.available() > 0) {
    const char ch = static_cast<char>(Serial.read());
    if (ch == '\n' || ch == '\r') {
      commandLine.trim();
      if (commandLine == "TRNG_RESET") {
        resetEntropyState();
      }
      commandLine = "";
    } else if (commandLine.length() < 24) {
      commandLine += ch;
    }
  }
}

void drawOled() {
  if (!oledAvailable) {
    return;
  }

  // Dynamic, not capped: each refresh derives its range from current variance.
  const int displayRange = max(8, static_cast<int>(sqrtf(max(varianceEma, 1.0f)) * 3.5f));

  display.clearDisplay();
  display.setTextSize(1);
  display.setTextColor(SSD1306_WHITE);
  display.setCursor(0, 0);
  display.print(healthOk ? "PHYSICAL TRNG" : "TRNG FAULT - NO DATA");

  display.drawRect(0, 11, OLED_WIDTH, 40, SSD1306_WHITE);
  for (uint8_t x = 0; x < OLED_WIDTH - 1; ++x) {
    const uint8_t i1 = (waveformHead + x) % OLED_WIDTH;
    const uint8_t i2 = (waveformHead + x + 1) % OLED_WIDTH;
    const int y1 = map(constrain(waveform[i1], -displayRange, displayRange),
                       -displayRange, displayRange, 49, 12);
    const int y2 = map(constrain(waveform[i2], -displayRange, displayRange),
                       -displayRange, displayRange, 49, 12);
    display.drawLine(x, y1, x + 1, y2, SSD1306_WHITE);
  }

  display.setCursor(0, 54);
  display.print("SD:");
  display.print(static_cast<int>(sqrtf(max(varianceEma, 0.0f))));
  display.print(" OUT:");
  display.print(bytesEmitted);
  display.display();
}

void setup() {
  if (BIAS_ENABLE_PIN >= 0) {
    pinMode(BIAS_ENABLE_PIN, OUTPUT);
    digitalWrite(BIAS_ENABLE_PIN, HIGH);
  }

  Serial.begin(SERIAL_BAUD);
  pinMode(NOISE_ADC_PIN, INPUT);
  analogReadResolution(12);
  analogSetPinAttenuation(NOISE_ADC_PIN, ADC_11db);

  // Let the analogue section settle, then start the DC tracker near its centre.
  delay(100);
  uint32_t total = 0;
  for (uint8_t i = 0; i < 64; ++i) {
    total += analogRead(NOISE_ADC_PIN);
    delay(2);
  }
  dcBaseline = static_cast<float>(total) / 64.0f;

  Wire.begin(OLED_SDA_PIN, OLED_SCL_PIN);
  oledAvailable = display.begin(SSD1306_SWITCHCAPVCC, OLED_I2C_ADDRESS);
  if (oledAvailable) {
    display.clearDisplay();
    display.display();
  }
}

void loop() {
  handleCommands();
  serviceEntropy();
  streamDashboardSample();

  static uint32_t lastOledAt = 0;
  if (millis() - lastOledAt >= OLED_UPDATE_MS) {
    lastOledAt = millis();
    drawOled();
  }
  yield();
}
