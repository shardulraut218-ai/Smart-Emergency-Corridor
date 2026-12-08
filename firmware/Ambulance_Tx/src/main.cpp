#include <Arduino.h>
#include <SPI.h>
#include <LoRa.h>
#include <TinyGPS++.h>
#include <Adafruit_GFX.h>
#include <Adafruit_ILI9341.h>

#define TFT_CS     15
#define TFT_DC     4
#define TFT_RST    2
#define LORA_SS    5
#define LORA_RST   12
#define LORA_DIO0  13
#define TOGGLE_BTN 0   // Built-in BOOT button on ESP32 (GPIO 0)

Adafruit_ILI9341 tft = Adafruit_ILI9341(TFT_CS, TFT_DC, TFT_RST);
TinyGPSPlus gps;
HardwareSerial gpsSerial(2);

bool emergencyMode = false;
bool lastButtonState = HIGH;
unsigned long lastLoRaSend = 0;

void drawHeader() {
  tft.fillScreen(ILI9341_NAVY);
  tft.fillRect(0, 0, 320, 42, ILI9341_RED);
  tft.setTextColor(ILI9341_WHITE);
  tft.setTextSize(2);
  tft.setCursor(15, 13);
  tft.print("EMERGENCY CORRIDOR");
}

void updateDisplay(float lat, float lng, bool isLiveGPS) {
  // Erase only the dynamic text area so the screen never blinks
  tft.fillRect(15, 55, 295, 155, ILI9341_NAVY);

  tft.setTextSize(2);
  tft.setCursor(15, 58);
  if (emergencyMode) {
    tft.setTextColor(ILI9341_GREEN);
    tft.print("STATUS: CORRIDOR ACTIVE");
  } else {
    tft.setTextColor(ILI9341_YELLOW);
    tft.print("STATUS: STANDBY MODE");
  }

  tft.setTextColor(ILI9341_WHITE);
  tft.setCursor(15, 100);
  tft.print("Lat: " + String(lat, 5));
  tft.setCursor(15, 130);
  tft.print("Lng: " + String(lng, 5));

  tft.setTextColor(isLiveGPS ? ILI9341_GREEN : ILI9341_CYAN);
  tft.setTextSize(1);
  tft.setCursor(15, 165);
  tft.print(isLiveGPS ? "GPS: LIVE SATELLITE LOCK" : "GPS: INDOOR DEMO COORDINATES");

  tft.setTextColor(ILI9341_WHITE);
  tft.setCursor(15, 185);
  tft.print("Press BOOT button to toggle Emergency");
}

void setup() {
  Serial.begin(115200);
  pinMode(TOGGLE_BTN, INPUT_PULLUP);
  gpsSerial.begin(9600, SERIAL_8N1, 16, 17);

  tft.begin();
  tft.setRotation(1);

  LoRa.setPins(LORA_SS, LORA_RST, LORA_DIO0);
  if (!LoRa.begin(433E6)) {
    tft.fillScreen(ILI9341_BLACK);
    tft.setTextColor(ILI9341_RED);
    tft.setTextSize(2);
    tft.setCursor(10, 40);
    tft.print("LoRa Init Failed!");
    while (1);
  }
  LoRa.setSyncWord(0xF3);

  drawHeader();
  updateDisplay(18.46360, 73.86820, false);
}

void loop() {
  // 1. Instant button check (responds immediately without waiting for LoRa delay)
  bool currentBtn = digitalRead(TOGGLE_BTN);
  if (lastButtonState == HIGH && currentBtn == LOW) {
    emergencyMode = !emergencyMode;
    float lat = gps.location.isValid() ? gps.location.lat() : 18.46360;
    float lng = gps.location.isValid() ? gps.location.lng() : 73.86820;
    updateDisplay(lat, lng, gps.location.isValid());
    lastLoRaSend = 0; // Force immediate LoRa broadcast on button press
    delay(250);       // Debounce
  }
  lastButtonState = currentBtn;

  // 2. Read GPS stream continuously
  while (gpsSerial.available() > 0) {
    gps.encode(gpsSerial.read());
  }

  // 3. Broadcast LoRa state every 1.2 seconds
  if (millis() - lastLoRaSend > 1200) {
    lastLoRaSend = millis();
    float lat = gps.location.isValid() ? gps.location.lat() : 18.46360;
    float lng = gps.location.isValid() ? gps.location.lng() : 73.86820;

    LoRa.beginPacket();
    if (emergencyMode) {
      LoRa.print("EMERGENCY_CORRIDOR_ACTIVE,");
      LoRa.print(lat, 6);
      LoRa.print(",");
      LoRa.print(lng, 6);
    } else {
      LoRa.print("CORRIDOR_CLEARED");
    }
    LoRa.endPacket();

    updateDisplay(lat, lng, gps.location.isValid());
  }
}
