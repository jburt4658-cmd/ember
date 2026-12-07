// EMBER Motion Controller: prototype firmware for the Adafruit Matrix Portal S3
// with a 32x32 HUB75 RGB LED panel.
//
// Motion over Bluetooth Low Energy, gestures, and the LED panel as a display the
// console draws on. Protocol: ../../PROTOCOL.md
//
// Arduino IDE setup:
//   Boards Manager: "esp32" by Espressif (3.x). Board: "Adafruit MatrixPortal ESP32-S3".
//   Libraries: "Adafruit Protomatter", "Adafruit LIS3DH" (installs Adafruit GFX and
//   Adafruit BusIO with them). Bluetooth uses the ESP32 core's built-in BLE library.
//   Tools > USB CDC On Boot: Enabled (for Serial messages).

#include <Adafruit_Protomatter.h>
#include <Adafruit_LIS3DH.h>
#include <Wire.h>
#include <BLEDevice.h>
#include <BLEServer.h>
#include <BLE2902.h>

#define FW_VERSION "0.4"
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

BLECharacteristic *motionChar, *gestureChar, *ledsChar, *infoChar;
volatile bool connected = false;
volatile bool consoleDrew = false;      // the console has drawn: stop our idle animation

// Ambient animations (connected, nothing drawing on the panel): tinted with an
// accent colour the console sends for the game being played (0x0A).
const uint8_t DEFAULT_ACCENT[3] = {255, 112, 40};   // EMBER orange
volatile uint8_t accentR = 255, accentG = 112, accentB = 40;
volatile uint8_t ambientEffect = 0;                  // 0 = cycle through them all

enum Gesture : uint8_t { G_TAP = 1, G_DOUBLE_TAP, G_SHAKE, G_FLICK_LEFT, G_FLICK_RIGHT, G_FLICK_UP, G_FLICK_DOWN };

class ServerEvents : public BLEServerCallbacks {
  void onConnect(BLEServer *s) override {
    connected = true;
    Serial.println("console connected");
  }
  void onDisconnect(BLEServer *s) override {
    connected = false;
    consoleDrew = false;
    Serial.println("console disconnected: advertising again");
    BLEDevice::startAdvertising();
  }
};

// LED drawing commands (PROTOCOL.md), from Bluetooth or USB.
void handleLed(const uint8_t *d, size_t n) {
  if (n < 1) return;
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
    handleLed((const uint8_t *)v.c_str(), v.length());
  }
};

void startBle() {
  BLEDevice::init("EMBER Motion");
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
  infoChar = svc->createCharacteristic(INFO_UUID, BLECharacteristic::PROPERTY_READ);
  String info = String("{\"name\":\"EMBER Motion\",\"fw\":\"") + FW_VERSION + "\",\"w\":" + MATRIX_W +
                ",\"h\":" + MATRIX_H + ",\"accel\":\"LIS3DH\",\"gyro\":false,\"proto\":2}";
  infoChar->setValue((uint8_t *)info.c_str(), info.length());
  svc->start();

  BLEAdvertising *adv = BLEDevice::getAdvertising();
  adv->addServiceUUID(SERVICE_UUID);
  adv->setScanResponse(true);
  BLEDevice::startAdvertising();
}

// ------------------------------------------------------------- gestures ----
// Shake: several strong jolts in a short time. Flick: one sharp sideways or
// up/down push. Taps come from the LIS3DH's own click detector.
const float G = 1000.0f;                // milli-g per g
uint32_t shakePeaks[6];
uint8_t shakeCount = 0;
uint32_t lastGestureMs = 0;

// USB mode (no Bluetooth needed): the PC sends "S1" to start streaming;
// motion goes out as "M ax ay az" lines, gestures as "G n", and LED commands
// come in as "L <hex bytes>" lines (the same bytes as the Bluetooth LEDs writes).
bool usbStreaming = false;

void sendGesture(uint8_t g) {
  lastGestureMs = millis();
  Serial.printf("G %d\n", g);
  if (connected) {
    gestureChar->setValue(&g, 1);
    gestureChar->notify();
  }
}

void detectGestures(float ax, float ay, float az) {
  uint32_t now = millis();
  float mag = sqrtf(ax * ax + ay * ay + az * az);
  if (now - lastGestureMs < 350) return;      // let one gesture finish before the next

  // Shake: 3+ peaks over 2.2 g within 700 ms.
  static bool aboveShake = false;
  if (mag > 2.2f * G && !aboveShake) {
    aboveShake = true;
    shakePeaks[shakeCount % 6] = now;
    shakeCount++;
    int recent = 0;
    for (int i = 0; i < 6 && i < shakeCount; i++)
      if (now - shakePeaks[i] < 700) recent++;
    if (recent >= 3) {
      shakeCount = 0;
      sendGesture(G_SHAKE);
      return;
    }
  } else if (mag < 1.6f * G) {
    aboveShake = false;
  }

  // Flick: a single strong push on x (left/right) or z (up/down), not part of a shake.
  if (shakeCount == 0 || now - shakePeaks[(shakeCount - 1) % 6] > 700) {
    if (fabsf(ax) > 1.8f * G && fabsf(ax) > fabsf(az)) sendGesture(ax > 0 ? G_FLICK_RIGHT : G_FLICK_LEFT);
    else if (fabsf(az - G) > 1.8f * G && fabsf(az - G) > fabsf(ax)) sendGesture(az > G ? G_FLICK_UP : G_FLICK_DOWN);
  }

  // Taps: the LIS3DH detects single and double clicks itself.
  uint8_t click = lis.getClick();
  if (click & 0x30) {
    if (click & 0x20) sendGesture(G_DOUBLE_TAP);
    else if (click & 0x10) sendGesture(G_TAP);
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

void drawPairing(uint32_t t) {
  matrix.fillScreen(0);
  int cx = MATRIX_W / 2;
  float flicker = 0.85f + 0.15f * sinf(t / 120.0f);
  for (int y = 0; y < 20; y++) {               // diamond flame, orange outside, yellow core
    int half = y < 10 ? y : 19 - y;
    for (int x = -half; x <= half; x++) {
      bool core = abs(x) < half - 2 && y > 6;
      matrix.drawPixel(cx + x, 4 + y, core ? colour(255, 190 * flicker, 60) : colour(255 * flicker, 90, 20));
    }
  }
  for (int i = 0; i < 3; i++) {
    bool on = ((t / 300) % 3) == (uint32_t)i;
    matrix.fillRect(cx - 7 + i * 6, 27, 3, 3, on ? colour(255, 255, 255) : colour(60, 60, 60));
  }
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

// ---------------------------------------------------------------- setup ----
void setup() {
  Serial.begin(115200);
  ProtomatterStatus status = matrix.begin();
  Serial.printf("matrix: %d (0 = OK)\n", (int)status);

  haveAccel = lis.begin(0x19);
  Serial.printf("accelerometer: %s\n", haveAccel ? "LIS3DH found" : "NOT FOUND");
  if (haveAccel) {
    lis.setRange(LIS3DH_RANGE_8_G);           // room for strong swings
    lis.setDataRate(LIS3DH_DATARATE_100_HZ);
    lis.setClick(2, 60);                       // single + double tap; threshold for 8 g range
  }
  startBle();
  Serial.println("advertising as \"EMBER Motion\"");
}

// ----------------------------------------------------------------- loop ----
uint16_t seq = 0;
uint32_t lastSample = 0, lastIdle = 0;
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
    if (usbLen >= 2 && usbLine[0] == 'S') {
      usbStreaming = usbLine[1] == '1';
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

void loop() {
  uint32_t now = millis();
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
    if (connected) {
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
  if (!consoleDrew && now - lastIdle > 50) {
    lastIdle = now;
    drawIdle(now);
  }
  delay(1);
}
