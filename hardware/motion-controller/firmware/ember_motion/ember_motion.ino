// EMBER Motion Controller: prototype firmware for the Adafruit Matrix Portal S3
// with a 32x32 HUB75 RGB LED panel.
//
// Motion over Bluetooth Low Energy, gestures, and the LED panel as a display the
// console draws on. Protocol: ../../PROTOCOL.md
//
// Arduino IDE setup:
//   Boards Manager: "esp32" by Espressif (3.x). Board: "Adafruit MatrixPortal ESP32-S3".
//   Tools > Partition Scheme: the default, "TinyUF2 8MB (2MB APP/3.7MB FATFS)":
//   it has the two app slots that updates over Bluetooth need (firmware 0.6+).
//   Libraries: "Adafruit Protomatter", "Adafruit LIS3DH" (installs Adafruit GFX and
//   Adafruit BusIO with them). Bluetooth uses the ESP32 core's built-in BLE library.
//   Tools > USB CDC On Boot: Enabled (for Serial messages).

#include <Adafruit_Protomatter.h>
#include <Adafruit_LIS3DH.h>
#include <Wire.h>
#include <BLEDevice.h>
#include <BLEServer.h>
#include <BLE2902.h>
#include <Update.h>
#include <Preferences.h>
#include "mbedtls/sha256.h"
#include "mbedtls/pk.h"

#define FW_VERSION "0.9"
#define PROTO 5
#define MATRIX_W 32
#define MATRIX_H 32

// ---------------------------------------------------------------- matrix ----
// Matrix Portal S3 HUB75 pins. This panel's colour channels are in a different
// order from Adafruit's examples ({42, 41, 40, 38, 39, 37}): R1 G1 B1 R2 G2 B2 here.
uint8_t rgbPins[] = {40, 42, 41, 37, 38, 39};
uint8_t addrPins[] = {45, 36, 48, 35, 21};
uint8_t clockPin = 2, latchPin = 47, oePin = 14;
// 32x32 panel: 1/16 scan = 4 address lines; 4-bit colour; double-buffered.
Adafruit_Protomatter matrix(MATRIX_W, 4, 1, rgbPins, 4, addrPins, clockPin, latchPin, oePin, true);
uint8_t brightness = 160;

uint16_t colour(uint8_t r, uint8_t g, uint8_t b) {
  return matrix.color565(r * brightness / 255, g * brightness / 255, b * brightness / 255);
}

// ----------------------------------------------------------------- motion ----
Adafruit_LIS3DH lis;
bool haveAccel = false;

// ------------------------------------------------------------------ BLE ----
#define SERVICE_UUID "4e9a0001-7f21-4c5b-9e1d-6d2a8e1b0000"
#define MOTION_UUID  "4e9a0002-7f21-4c5b-9e1d-6d2a8e1b0000"
#define GESTURE_UUID "4e9a0003-7f21-4c5b-9e1d-6d2a8e1b0000"
#define LEDS_UUID    "4e9a0004-7f21-4c5b-9e1d-6d2a8e1b0000"
#define INFO_UUID    "4e9a0005-7f21-4c5b-9e1d-6d2a8e1b0000"
#define OTA_UUID     "4e9a0006-7f21-4c5b-9e1d-6d2a8e1b0000"

// Firmware updates must be signed with the EMBER motion firmware key
// (ECDSA P-256 over the image's SHA-256); this is its public half
// (overlay/etc/ember/motion-firmware.pub). Anything else is refused, so nobody
// nearby can put their own firmware on a controller.
const char FIRMWARE_PUBKEY[] = "-----BEGIN PUBLIC KEY-----\nMFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAEQoNmpgBR/bVjr8h06hwzzytBhS+G\nuRIoMX+KMKlSjwKVUUSZLT8LHnaFpCiSQjYBBAZZgmWRDn0yze55OoNb6g==\n-----END PUBLIC KEY-----\n";

BLECharacteristic *motionChar, *gestureChar, *ledsChar, *infoChar, *otaChar;
volatile bool connected = false;
volatile bool justConnected = false;   // set by Bluetooth, handled in loop()
bool consoleDrew = false;               // the console has drawn: stop our idle animation
uint32_t connectedFlashUntil = 0;       // a green tick when a console connects
uint32_t identifyUntil = 0;             // 0x0B: flash so the player can tell which controller this is
uint32_t updatedUntil = 0;              // just started with new firmware: say so on the panel
char shortId[5] = "0000";               // last 4 hex digits of the Bluetooth address
char deviceName[24] = "EMBER Motion";

// LED commands arrive on the Bluetooth task (the other CPU core) while loop()
// draws: drawing from both at once garbles the panel. So writes are queued
// here and drawn by loop() only.
struct LedPacket { uint8_t kind; uint16_t len; uint8_t data[250]; };   // kind: 0 LEDs, 1 update
const int LED_QUEUE = 24;
LedPacket ledQueue[LED_QUEUE];
volatile int ledHead = 0, ledTail = 0;   // written by Bluetooth / by loop()
portMUX_TYPE ledLock = portMUX_INITIALIZER_UNLOCKED;
uint32_t ledDropped = 0;

void queueLed(const uint8_t *d, size_t n, uint8_t kind = 0) {
  if (n == 0 || n > sizeof(ledQueue[0].data)) return;
  portENTER_CRITICAL(&ledLock);
  int next = (ledHead + 1) % LED_QUEUE;
  if (next == ledTail) {
    ledDropped++;                        // loop() is behind: drop (the console sends whole frames again)
  } else {
    ledQueue[ledHead].kind = kind;
    ledQueue[ledHead].len = n;
    memcpy(ledQueue[ledHead].data, d, n);
    ledHead = next;
  }
  portEXIT_CRITICAL(&ledLock);
}

// Ambient animations (connected, nothing drawing on the panel): tinted with an
// accent colour the console sends for the game being played (0x0A).
const uint8_t DEFAULT_ACCENT[3] = {255, 112, 40};   // EMBER orange
volatile uint8_t accentR = 255, accentG = 112, accentB = 40;
volatile uint8_t ambientEffect = 0;                  // 0 = cycle through them all

enum Gesture : uint8_t { G_TAP = 1, G_DOUBLE_TAP, G_SHAKE, G_FLICK_LEFT, G_FLICK_RIGHT, G_FLICK_UP, G_FLICK_DOWN };

class ServerEvents : public BLEServerCallbacks {
  void onConnect(BLEServer *s) override {
    connected = true;
    justConnected = true;
    Serial.println("console connected");
  }
  void onDisconnect(BLEServer *s) override {
    connected = false;
    queueLed((const uint8_t *)"\x09", 1);   // back to our own screen (via loop())
    queueLed((const uint8_t *)"\x04", 1, 1);  // and stop any update that was under way
    Serial.println("console disconnected: advertising again");
    BLEDevice::startAdvertising();
  }
};

// LED drawing commands (PROTOCOL.md), from Bluetooth or USB. loop() only.
void handleLed(const uint8_t *d, size_t n) {
  if (n < 1) return;
  if (d[0] == 0x0B) {                   // identify: flash for 2 seconds
    identifyUntil = millis() + 2000;
    return;
  }
  if (d[0] == 0x09) {                   // back to the controller's own screen (a game quit)
    consoleDrew = false;
    accentR = DEFAULT_ACCENT[0]; accentG = DEFAULT_ACCENT[1]; accentB = DEFAULT_ACCENT[2];
    ambientEffect = 0;
    return;
  }
  if (d[0] == 0x0A) {                   // ambient: effect (0 = cycle), accent r g b
    if (n >= 5) {
      ambientEffect = d[1];
      accentR = d[2]; accentG = d[3]; accentB = d[4];
    }
    consoleDrew = false;
    return;
  }
  consoleDrew = true;
  switch (d[0]) {
    case 0x01:  // clear
      matrix.fillScreen(0);
      break;
    case 0x02:  // fill r g b
      if (n >= 4) matrix.fillScreen(colour(d[1], d[2], d[3]));
      break;
    case 0x03:  // brightness
      if (n >= 2) brightness = d[1];
      break;
    case 0x04:  // text x y r g b size utf8...
      if (n >= 7) {
        matrix.setTextWrap(false);
        matrix.setCursor((int8_t)d[1], (int8_t)d[2]);
        matrix.setTextColor(colour(d[3], d[4], d[5]));
        matrix.setTextSize(constrain(d[6], 1, 4));
        for (size_t i = 7; i < n; i++) matrix.write(d[i]);
      }
      break;
    case 0x05: {  // pixels x y count rgb565be...
      if (n < 4) break;
      int x = d[1], y = d[2], count = d[3];
      for (int i = 0; i < count && 4 + i * 2 + 1 < (int)n; i++) {
        uint16_t px = (d[4 + i * 2] << 8) | d[5 + i * 2];
        // Re-apply brightness to the 565 colour.
        uint8_t r = ((px >> 11) & 0x1F) << 3, g = ((px >> 5) & 0x3F) << 2, b = (px & 0x1F) << 3;
        matrix.drawPixel(x + i, y, colour(r, g, b));
      }
      break;
    }
    case 0x06:  // show
      matrix.show();
      break;
    case 0x07:  // rect x y w h r g b
      if (n >= 8) matrix.fillRect(d[1], d[2], d[3], d[4], colour(d[5], d[6], d[7]));
      break;
    case 0x08: {  // batch: length, command, length, command... (a whole frame in one write)
      size_t i = 1;
      while (i < n) {
        size_t len = d[i];
        if (len == 0 || i + 1 + len > n) break;
        if (d[i + 1] != 0x08) handleLed(d + i + 1, len);
        i += 1 + len;
      }
      break;
    }
  }
}

class LedWrites : public BLECharacteristicCallbacks {
  void onWrite(BLECharacteristic *c) override {
    auto v = c->getValue();            // String (core 3.x) or std::string (core 2.x)
    queueLed((const uint8_t *)v.c_str(), v.length());
  }
};

class OtaWrites : public BLECharacteristicCallbacks {
  void onWrite(BLECharacteristic *c) override {
    auto v = c->getValue();
    queueLed((const uint8_t *)v.c_str(), v.length(), 1);   // written to flash by loop()
  }
};

String infoJson() {
  return String("{\"name\":\"") + deviceName + "\",\"id\":\"" + shortId + "\",\"fw\":\"" + FW_VERSION +
         "\",\"w\":" + MATRIX_W + ",\"h\":" + MATRIX_H + ",\"accel\":\"" + (haveAccel ? "LIS3DH" : "none") +
         "\",\"gyro\":false,\"proto\":" + PROTO + ",\"ota\":1}";
}

void startBle() {
  // A name of its own ("EMBER Motion 3F2A"), so two controllers can be told
  // apart when pairing; the panel shows the same 4 characters while it waits.
  uint64_t mac = ESP.getEfuseMac();
  snprintf(shortId, sizeof(shortId), "%02X%02X", (uint8_t)(mac >> 32), (uint8_t)(mac >> 40));
  snprintf(deviceName, sizeof(deviceName), "EMBER Motion %s", shortId);
  BLEDevice::init(deviceName);
  BLEDevice::setMTU(247);
  BLEServer *server = BLEDevice::createServer();
  server->setCallbacks(new ServerEvents());
  BLEService *svc = server->createService(SERVICE_UUID);

  motionChar = svc->createCharacteristic(MOTION_UUID, BLECharacteristic::PROPERTY_NOTIFY);
  motionChar->addDescriptor(new BLE2902());
  gestureChar = svc->createCharacteristic(GESTURE_UUID, BLECharacteristic::PROPERTY_NOTIFY);
  gestureChar->addDescriptor(new BLE2902());
  ledsChar = svc->createCharacteristic(LEDS_UUID, BLECharacteristic::PROPERTY_WRITE | BLECharacteristic::PROPERTY_WRITE_NR);
  ledsChar->setCallbacks(new LedWrites());
  otaChar = svc->createCharacteristic(OTA_UUID, BLECharacteristic::PROPERTY_WRITE | BLECharacteristic::PROPERTY_WRITE_NR |
                                                BLECharacteristic::PROPERTY_NOTIFY);
  otaChar->addDescriptor(new BLE2902());
  otaChar->setCallbacks(new OtaWrites());
  infoChar = svc->createCharacteristic(INFO_UUID, BLECharacteristic::PROPERTY_READ);
  String info = infoJson();
  infoChar->setValue((uint8_t *)info.c_str(), info.length());
  svc->start();

  BLEAdvertising *adv = BLEDevice::getAdvertising();
  adv->addServiceUUID(SERVICE_UUID);
  adv->setScanResponse(true);
  // Leave the console's own connection timing (30-50 ms) alone: asking for a
  // very short one (as 0.5-0.6 did) took so much of the radio's time that a
  // gamepad connecting afterwards could stop responding.
  BLEDevice::startAdvertising();
}

// ------------------------------------------------------------- gestures ----
// Gestures use the movement only: gravity (a slow average of the readings) is
// taken away first, so they work however the controller is held.
//   Shake: 3+ jolts within 700 ms (at most one a second).
//   Flick: one sharp push left/right/up/down. A push is followed by a jolt the
//          other way when the hand stops, and a shake starts like a push, so a
//          flick is only sent 250 ms after the push if no third jolt came.
//   Taps: the LIS3DH's own click detector.
const float G = 1000.0f;                // milli-g per g
const float JOLT = 1500.0f;             // movement (gravity taken away) that counts as a jolt
const float JOLT_END = 900.0f;
uint32_t joltTimes[6];
uint8_t joltCount = 0;
uint32_t lastGestureMs = 0, lastShakeMs = 0;
float gravX = 0, gravY = 0, gravZ = G;
bool haveGravity = false;
bool inJolt = false;
float joltPeak = 0, joltDx = 0, joltDz = 0;   // the strongest moment of the current jolt
uint8_t pendingFlick = 0;
uint32_t pendingFlickAt = 0, pendingSince = 0;

// USB mode (no Bluetooth needed): the PC sends "S1" to start streaming (and
// again every second or so: streaming stops 3 s after the PC goes quiet);
// motion goes out as "M ax ay az" lines, gestures as "G n", and LED commands
// come in as "L <hex bytes>" lines (the same bytes as the Bluetooth LEDs writes).
bool usbStreaming = false;
uint32_t usbLastSeen = 0;

void sendGesture(uint8_t g) {
  lastGestureMs = millis();
  Serial.printf("G %d\n", g);
  if (connected) {
    gestureChar->setValue(&g, 1);
    gestureChar->notify();
  }
}

int recentJolts(uint32_t now, uint32_t window) {
  int n = 0;
  for (int i = 0; i < 6 && i < joltCount; i++)
    if (now - joltTimes[i] < window) n++;
  return n;
}

void detectGestures(float ax, float ay, float az) {
  uint32_t now = millis();
  if (!haveGravity) { gravX = ax; gravY = ay; gravZ = az; haveGravity = true; }
  const float k = 0.04f;                // ~250 ms average at 100 samples a second
  float dx = ax - gravX, dy = ay - gravY, dz = az - gravZ;
  float mag = sqrtf(dx * dx + dy * dy + dz * dz);
  if (mag < JOLT_END) {                 // (don't let a swing drag the gravity estimate)
    gravX += dx * k; gravY += dy * k; gravZ += dz * k;
  }

  // Jolts: shakes and flicks.
  if (!inJolt && mag > JOLT) {
    inJolt = true;
    joltPeak = 0;
    joltTimes[joltCount % 6] = now;
    joltCount++;
    if (recentJolts(now, 700) >= 3) {
      pendingFlick = 0;
      if ((int32_t)(now - lastShakeMs) > 1000) {     // one shake a second at most, however long it goes on
        lastShakeMs = now;
        sendGesture(G_SHAKE);
      }
    }
  }
  if (inJolt) {
    if (mag > joltPeak) { joltPeak = mag; joltDx = dx; joltDz = dz; }
    if (mag < JOLT_END) {
      inJolt = false;
      if (!pendingFlick && recentJolts(now, 700) == 1 && (int32_t)(now - lastGestureMs) > 350 && (int32_t)(now - lastShakeMs) > 700) {
        // The first jolt: a flick in its direction, unless a shake follows.
        if (fabsf(joltDx) > fabsf(joltDz)) pendingFlick = joltDx > 0 ? G_FLICK_RIGHT : G_FLICK_LEFT;
        else pendingFlick = joltDz > 0 ? G_FLICK_UP : G_FLICK_DOWN;
        pendingFlickAt = now + 250;
        pendingSince = now;
      }
    }
  }
  if (pendingFlick && now >= pendingFlickAt) {
    if (recentJolts(now, now - pendingSince + 400) <= 2) sendGesture(pendingFlick);
    pendingFlick = 0;
  }

  // Taps: the LIS3DH detects single and double clicks itself.
  uint8_t click = lis.getClick();
  if ((click & 0x30) && (int32_t)(now - lastGestureMs) > 250) {
    pendingFlick = 0;                   // a tap jolts too: it isn't a flick
    sendGesture((click & 0x20) ? G_DOUBLE_TAP : G_TAP);
  }
}

// ------------------------------------------------------------ idle look ----
// Not connected: the EMBER flame with "waiting" dots. Connected and nothing
// drawing on the panel: ambient animations in the accent colour.

// Accent palette: black -> accent -> white as level goes 0 -> 255.
uint16_t tint(uint8_t level) {
  if (level < 170) {
    return colour(accentR * level / 170, accentG * level / 170, accentB * level / 170);
  }
  uint8_t k = (level - 170) * 3;     // 0..255
  return colour(accentR + (255 - accentR) * k / 255, accentG + (255 - accentG) * k / 255,
                accentB + (255 - accentB) * k / 255);
}

// Waiting for a console: the EMBER flame, this controller's code (the end of
// its name, "EMBER Motion 3F2A", as the console lists it) and waiting dots.
void drawPairing(uint32_t t) {
  matrix.fillScreen(0);
  int cx = MATRIX_W / 2;
  float flicker = 0.85f + 0.15f * sinf(t / 120.0f);
  for (int y = 0; y < 16; y++) {               // diamond flame, orange outside, yellow core
    int half = y < 8 ? y : 15 - y;
    for (int x = -half; x <= half; x++) {
      bool core = abs(x) < half - 2 && y > 5;
      matrix.drawPixel(cx + x, 1 + y, core ? colour(255, 190 * flicker, 60) : colour(255 * flicker, 90, 20));
    }
  }
  matrix.setTextWrap(false);
  matrix.setTextSize(1);
  matrix.setTextColor(colour(200, 190, 180));
  matrix.setCursor(cx - 12, 19);
  matrix.print(shortId);
  for (int i = 0; i < 3; i++) {
    bool on = ((t / 300) % 3) == (uint32_t)i;
    matrix.fillRect(cx - 7 + i * 6, 29, 2, 2, on ? colour(255, 255, 255) : colour(60, 60, 60));
  }
}

// A console connected: a green tick.
void drawConnected(uint32_t left) {
  matrix.fillScreen(0);
  uint16_t c = colour(60, 230, 90);
  for (int w = -1; w <= 1; w++) {
    matrix.drawLine(8, 16 + w, 13, 21 + w, c);
    matrix.drawLine(13, 21 + w, 24, 10 + w, c);
  }
}

// Just updated: "NEW" and the version, in green.
void drawUpdated() {
  matrix.fillScreen(0);
  matrix.setTextWrap(false);
  matrix.setTextSize(1);
  matrix.setTextColor(colour(60, 230, 90));
  matrix.setCursor(7, 6);
  matrix.print("NEW");
  matrix.setCursor(MATRIX_W / 2 - (int)strlen(FW_VERSION) * 3, 19);
  matrix.print(FW_VERSION);
}

// Identify: flash white with the controller's code.
void drawIdentify(uint32_t t) {
  bool on = (t / 250) % 2 == 0;
  matrix.fillScreen(on ? colour(255, 255, 255) : 0);
  matrix.setTextWrap(false);
  matrix.setTextSize(1);
  matrix.setTextColor(on ? 0 : colour(255, 255, 255));
  matrix.setCursor(MATRIX_W / 2 - 12, 12);
  matrix.print(shortId);
}

// 1. Fire (the classic "Doom fire": heat rises and cools).
uint8_t heat[MATRIX_W * (MATRIX_H + 1)];
void fxFire(uint32_t t) {
  for (int x = 0; x < MATRIX_W; x++) heat[MATRIX_H * MATRIX_W + x] = random(200, 256);
  for (int y = 1; y <= MATRIX_H; y++) {
    for (int x = 0; x < MATRIX_W; x++) {
      int r = random(0, 4);
      int dx = constrain(x - r + 1, 0, MATRIX_W - 1);
      int v = heat[y * MATRIX_W + x] - random(4, 26);     // cools as it rises: flames in the lower part
      heat[(y - 1) * MATRIX_W + dx] = v < 0 ? 0 : v;
    }
  }
  for (int y = 0; y < MATRIX_H; y++)
    for (int x = 0; x < MATRIX_W; x++) matrix.drawPixel(x, y, tint(heat[y * MATRIX_W + x]));
}

// 2. Embers rising.
struct Ember { float x, y, vy; uint8_t life; };
Ember embers[40];
void fxEmbers(uint32_t t) {
  matrix.fillScreen(0);
  for (auto &e : embers) {
    if (e.life == 0) {
      e.x = random(0, MATRIX_W); e.y = MATRIX_H + random(0, 10);
      e.vy = 0.2f + random(0, 100) / 250.0f; e.life = random(160, 255);
    }
    e.y -= e.vy;
    e.x += sinf((t / 400.0f) + e.y * 0.3f) * 0.15f;
    if (e.y < -1 || e.life < 4) { e.life = 0; continue; }
    e.life -= 2;
    matrix.drawPixel((int)e.x, (int)e.y, tint(e.life));
  }
}

// 3. Plasma.
void fxPlasma(uint32_t t) {
  float tt = t / 1000.0f;
  for (int y = 0; y < MATRIX_H; y++)
    for (int x = 0; x < MATRIX_W; x++) {
      float v = sinf(x * 0.22f + tt) + sinf(y * 0.17f + tt * 1.3f) + sinf((x + y) * 0.12f + tt * 0.7f)
              + sinf(sqrtf((x - 16) * (x - 16) + (y - 16) * (y - 16)) * 0.25f - tt * 1.1f);
      float k = (v + 4) / 8;                      // 0..1
      matrix.drawPixel(x, y, tint((uint8_t)(k * k * 235)));
    }
}

// 4. Ripples from the centre.
void fxRipples(uint32_t t) {
  float tt = t / 1000.0f;
  for (int y = 0; y < MATRIX_H; y++)
    for (int x = 0; x < MATRIX_W; x++) {
      float d = sqrtf((x - 15.5f) * (x - 15.5f) + (y - 15.5f) * (y - 15.5f));
      float v = 0.5f + 0.5f * sinf(d * 0.7f - tt * 4.0f);
      float fade = 1.0f - d / 23.0f;
      matrix.drawPixel(x, y, tint((uint8_t)(v * v * 220 * (fade < 0 ? 0 : fade))));
    }
}

// 5. Twinkling stars.
void fxStars(uint32_t t) {
  matrix.fillScreen(0);
  for (int i = 0; i < 45; i++) {
    int x = (i * 37 + 11) % MATRIX_W, y = (i * 53 + 7) % MATRIX_H;
    float v = 0.5f + 0.5f * sinf(t / (300.0f + i * 23) + i);
    matrix.drawPixel(x, y, tint((uint8_t)(v * v * v * 255)));
  }
}

void drawIdle(uint32_t t) {
  if (!connected && !usbStreaming) {           // no console over Bluetooth or USB
    drawPairing(t);
  } else {
    uint8_t fx = ambientEffect ? ambientEffect : 1 + (t / 15000) % 5;   // a new one every 15 s
    switch (fx) {
      case 1: fxFire(t); break;
      case 2: fxEmbers(t); break;
      case 3: fxPlasma(t); break;
      case 4: fxRipples(t); break;
      default: fxStars(t); break;
    }
  }
  matrix.show();
}

// --------------------------------------------------------------- updates ----
// Firmware updates over Bluetooth (PROTOCOL.md, "Firmware updates"). The new
// firmware goes into the other app slot while this one keeps running; only
// once all of it has arrived, its SHA-256 matches and the signature checks out
// does the controller switch to it and restart. Anything else: it stays as it is.
bool otaActive = false;
uint32_t otaSize = 0, otaGot = 0, otaAcked = 0, otaLastMs = 0, otaRebootAt = 0;
int64_t otaAskedFor = -1;       // the offset we last asked the console to resend from (once per gap,
uint32_t otaAskedMs = 0;        // or again after 300 ms if that resend went missing too)
uint8_t otaHash[32], otaSig[80];
size_t otaSigLen = 0;
uint8_t otaResult = 0;          // shown on the panel: 0 none, 1 done, 2 failed
uint32_t otaResultUntil = 0;
mbedtls_sha256_context otaSha;

enum OtaReply : uint8_t { OTA_BEGUN = 0x81, OTA_PROGRESS = 0x82, OTA_DONE = 0x83, OTA_RESEND = 0x84 };
enum OtaError : uint8_t { OTA_OK = 0, OTA_BUSY = 1, OTA_NO_ROOM = 2, OTA_NO_SLOT = 3, OTA_BAD_HASH = 4,
                          OTA_BAD_SIGNATURE = 5, OTA_FLASH = 6, OTA_BAD_REQUEST = 7, OTA_NOT_STARTED = 8,
                          OTA_INCOMPLETE = 9, OTA_TIMEOUT = 10 };

uint32_t le32(const uint8_t *p) { return p[0] | p[1] << 8 | p[2] << 16 | (uint32_t)p[3] << 24; }

void otaReply(uint8_t type, uint8_t status, uint32_t value) {
  uint8_t p[6] = {type, status, (uint8_t)value, (uint8_t)(value >> 8), (uint8_t)(value >> 16), (uint8_t)(value >> 24)};
  Serial.printf("update: %02x %d %u\n", type, status, (unsigned)value);
  if (connected) {
    otaChar->setValue(p, sizeof(p));
    otaChar->notify();
  }
}

void otaFail(uint8_t why) {
  if (otaActive) Update.abort();
  otaActive = false;
  otaResult = 2;
  otaResultUntil = millis() + 3000;
  otaReply(OTA_DONE, why, otaGot);
}

bool signatureOk(const uint8_t *hash, const uint8_t *sig, size_t len) {
  mbedtls_pk_context pk;
  mbedtls_pk_init(&pk);
  int r = mbedtls_pk_parse_public_key(&pk, (const unsigned char *)FIRMWARE_PUBKEY, sizeof(FIRMWARE_PUBKEY));
  if (r == 0) r = mbedtls_pk_verify(&pk, MBEDTLS_MD_SHA256, hash, 32, sig, len);
  mbedtls_pk_free(&pk);
  return r == 0;
}

void handleOta(const uint8_t *d, size_t n) {
  if (n < 1) return;
  otaLastMs = millis();
  switch (d[0]) {
    case 0x01: {  // begin: size (4), SHA-256 (32), signature length (1), signature (DER)
      if (n < 38 || d[37] > sizeof(otaSig) || n < 38u + d[37]) { otaReply(OTA_BEGUN, OTA_BAD_REQUEST, 0); return; }
      if (otaActive) Update.abort();   // a new start replaces an unfinished one
      otaSize = le32(d + 1);
      memcpy(otaHash, d + 5, 32);
      otaSigLen = d[37];
      memcpy(otaSig, d + 38, otaSigLen);
      if (!Update.begin(otaSize, U_FLASH)) {
        otaActive = false;
        otaReply(OTA_BEGUN, Update.getError() == UPDATE_ERROR_SIZE ? OTA_NO_ROOM : OTA_NO_SLOT, Update.getError());
        return;
      }
      mbedtls_sha256_init(&otaSha);
      mbedtls_sha256_starts(&otaSha, 0);
      otaActive = true;
      otaGot = otaAcked = 0;
      otaAskedFor = -1;
      otaResult = 0;
      otaReply(OTA_BEGUN, OTA_OK, otaSize);
      break;
    }
    case 0x02: {  // data: offset (4), bytes
      if (!otaActive) { otaReply(OTA_DONE, OTA_NOT_STARTED, 0); return; }
      if (n < 6) return;
      uint32_t off = le32(d + 1);
      size_t len = n - 5;
      if (off != otaGot) {                     // a write went missing: start again from here
        if (off > otaGot && (otaAskedFor != otaGot || millis() - otaAskedMs > 300)) {
          otaAskedFor = otaGot;
          otaAskedMs = millis();
          otaReply(OTA_RESEND, 0, otaGot);
        }
        return;                               // (off < otaGot: an old duplicate)
      }
      if (otaGot + len > otaSize) { otaFail(OTA_BAD_REQUEST); return; }
      if (Update.write((uint8_t *)d + 5, len) != len) { otaFail(OTA_FLASH); return; }
      mbedtls_sha256_update(&otaSha, d + 5, len);
      otaGot += len;
      if (otaGot - otaAcked >= 2048 || otaGot == otaSize) {
        otaAcked = otaGot;
        otaReply(OTA_PROGRESS, 0, otaGot);
      }
      break;
    }
    case 0x03: {  // end: check everything, then switch to the new firmware
      if (!otaActive) { otaReply(OTA_DONE, OTA_NOT_STARTED, 0); return; }
      if (otaGot != otaSize) { otaFail(OTA_INCOMPLETE); return; }
      uint8_t hash[32];
      mbedtls_sha256_finish(&otaSha, hash);
      mbedtls_sha256_free(&otaSha);
      if (memcmp(hash, otaHash, 32) != 0) { otaFail(OTA_BAD_HASH); return; }
      if (!signatureOk(hash, otaSig, otaSigLen)) { otaFail(OTA_BAD_SIGNATURE); return; }
      if (!Update.end(true)) { otaFail(OTA_FLASH); return; }
      otaActive = false;
      otaResult = 1;
      otaResultUntil = millis() + 3000;
      otaRebootAt = millis() + 1200;          // (time for the reply to go out)
      otaReply(OTA_DONE, OTA_OK, otaSize);
      break;
    }
    case 0x04:  // abort
      if (otaActive) {
        Update.abort();
        otaActive = false;
      }
      break;
  }
}

// Updating: a progress bar (and a tick or a cross at the end).
void drawUpdate() {
  matrix.fillScreen(0);
  matrix.setTextWrap(false);
  matrix.setTextSize(1);
  if (otaResult == 1) {
    drawConnected(0);
    return;
  }
  if (otaResult == 2) {
    uint16_t c = colour(230, 50, 40);
    for (int w = -1; w <= 1; w++) {
      matrix.drawLine(9 + w, 9, 22 + w, 22, c);
      matrix.drawLine(22 + w, 9, 9 + w, 22, c);
    }
    return;
  }
  matrix.setTextColor(colour(200, 190, 180));
  matrix.setCursor(7, 6);
  matrix.print("UPD");
  int w = otaSize ? (int)((uint64_t)otaGot * 28 / otaSize) : 0;
  matrix.drawRect(1, 18, 30, 6, colour(90, 80, 70));
  if (w > 0) matrix.fillRect(2, 19, w, 4, colour(255, 112, 40));
}

// ---------------------------------------------------------------- setup ----
void setup() {
  Serial.begin(115200);
  ProtomatterStatus status = matrix.begin();
  Serial.printf("matrix: %d (0 = OK)\n", (int)status);

  // New firmware (after an update, or flashed by USB)? Show it for 4 s.
  Preferences prefs;
  if (prefs.begin("ember", false)) {
    String last = prefs.getString("fw", "");
    if (last != FW_VERSION) {
      if (last.length()) updatedUntil = millis() + 4000;
      prefs.putString("fw", FW_VERSION);
    }
    prefs.end();
  }

  haveAccel = lis.begin(0x19);
  Serial.printf("accelerometer: %s\n", haveAccel ? "LIS3DH found" : "NOT FOUND");
  if (haveAccel) {
    lis.setRange(LIS3DH_RANGE_8_G);           // room for strong swings
    lis.setDataRate(LIS3DH_DATARATE_100_HZ);
    lis.setClick(2, 60);                       // single + double tap; threshold for 8 g range
  }
  startBle();
  Serial.printf("advertising as \"%s\"\n", deviceName);
}

// ----------------------------------------------------------------- loop ----
uint16_t seq = 0;
uint8_t seq_sample = 0;
uint32_t lastSample = 0, lastIdle = 0;
bool identifyShown = false;           // identify drew over the console's picture
char usbLine[600];
size_t usbLen = 0;

int hexValue(char c) {
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'a' && c <= 'f') return c - 'a' + 10;
  if (c >= 'A' && c <= 'F') return c - 'A' + 10;
  return -1;
}

void readUsb() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c != '\n' && c != '\r') {
      if (usbLen < sizeof(usbLine) - 1) usbLine[usbLen++] = c;
      continue;
    }
    usbLine[usbLen] = 0;
    if (usbLen) usbLastSeen = millis();
    if (usbLen >= 2 && usbLine[0] == 'S') {
      bool on = usbLine[1] == '1';
      if (usbStreaming && !on) consoleDrew = false;
      usbStreaming = on;
    } else if (usbLen == 1 && usbLine[0] == 'I') {
      Serial.print("I ");
      Serial.println(infoJson());
    } else if (usbLen > 2 && usbLine[0] == 'L') {
      static uint8_t bytes[300];
      size_t n = 0;
      for (size_t i = 2; i + 1 < usbLen && n < sizeof(bytes); i += 2) {
        int hi = hexValue(usbLine[i]), lo = hexValue(usbLine[i + 1]);
        if (hi < 0 || lo < 0) break;
        bytes[n++] = hi << 4 | lo;
      }
      handleLed(bytes, n);
    }
    usbLen = 0;
  }
}

void drainLedQueue() {
  static LedPacket p;
  while (true) {
    portENTER_CRITICAL(&ledLock);
    bool empty = ledTail == ledHead;
    if (!empty) {
      p.kind = ledQueue[ledTail].kind;
      p.len = ledQueue[ledTail].len;
      memcpy(p.data, ledQueue[ledTail].data, p.len);
      ledTail = (ledTail + 1) % LED_QUEUE;
    }
    portEXIT_CRITICAL(&ledLock);
    if (empty) return;
    if (p.kind == 1) handleOta(p.data, p.len);
    else if (!otaActive) handleLed(p.data, p.len);      // (no drawing while updating)
  }
}

void loop() {
  uint32_t now = millis();
  if (justConnected) {
    justConnected = false;
    connectedFlashUntil = now + 700;
  }
  if (usbStreaming && now - usbLastSeen > 3000) {   // the PC stopped talking to us
    usbStreaming = false;
    consoleDrew = false;
  }
  if (haveAccel && now - lastSample >= 10) {       // 100 samples a second
    lastSample = now;
    sensors_event_t e;
    lis.getEvent(&e);                              // m/s^2
    // To the protocol's axes (x right, y forward, z up) in milli-g. If the
    // panel is mounted differently, swap/negate here.
    float ax = e.acceleration.x / 9.80665f * G;
    float ay = e.acceleration.y / 9.80665f * G;
    float az = e.acceleration.z / 9.80665f * G;
    detectGestures(ax, ay, az);
    if (usbStreaming) Serial.printf("M %d %d %d\n", (int)ax, (int)ay, (int)az);
    // Motion goes out 50 times a second (every other sample: gestures still use
    // all 100). Less airtime, so gamepads on the same console get theirs.
    if (connected && !otaActive && (seq_sample++ & 1) == 0) {   // (none while updating)
      uint8_t p[16] = {0};
      int16_t v[6] = {(int16_t)ax, (int16_t)ay, (int16_t)az, 0, 0, 0};
      p[0] = seq & 0xFF;
      p[1] = seq >> 8;
      seq++;
      memcpy(p + 2, v, sizeof(v));                 // ESP32 is little-endian, like the protocol
      p[14] = 0;                                   // flags: no gyroscope, not charging
      p[15] = 255;                                 // battery unknown (USB powered)
      motionChar->setValue(p, sizeof(p));
      motionChar->notify();
    }
  }
  readUsb();
  drainLedQueue();
  // (millis() now, not `now`: otaLastMs was set while handling the queue
  // above, after `now`, and now - otaLastMs would wrap round to ~49 days:
  // firmware 0.6-0.7 gave up on every update this way.)
  if (otaActive && (int32_t)(millis() - otaLastMs) > 15000) otaFail(OTA_TIMEOUT);   // the console went away
  if (otaRebootAt && (int32_t)(now - otaRebootAt) > 0) ESP.restart();
  if (otaActive || (int32_t)(otaResultUntil - now) > 0) {
    if (now - lastIdle > 100) {
      lastIdle = now;
      drawUpdate();
      matrix.show();
    }
    if (!otaActive) consoleDrew = false;      // afterwards: our own screen until the console draws
    delay(1);
    return;
  }
  // Feedback: identify goes over anything for 2 s (then back to our own
  // screen until the console draws again); the connected tick shows only until
  // the console draws something.
  bool identifying = (int32_t)(identifyUntil - now) > 0;
  bool updated = (int32_t)(updatedUntil - now) > 0;
  bool tick = !consoleDrew && (int32_t)(connectedFlashUntil - now) > 0;
  bool feedback = identifying || updated || tick;
  if (feedback && now - lastIdle > 50) {
    lastIdle = now;
    if (identifying) { drawIdentify(now); identifyShown = true; }
    else if (updated) { drawUpdated(); identifyShown = true; }   // (then our screen until the console draws)
    else drawConnected(connectedFlashUntil - now);
    matrix.show();
  } else if (!feedback && (!consoleDrew || identifyShown) && now - lastIdle > 50) {
    lastIdle = now;
    if (identifyShown) { consoleDrew = false; identifyShown = false; }
    drawIdle(now);
  }
  delay(1);
}
