#include <Arduino.h>
#include <SPI.h>
#include <LoRa.h>

// LoRa SX1278 Pins
#define LORA_SS 5
#define LORA_RST 12
#define LORA_DIO0 13

// Traffic Light LED Pins
#define RED_PIN 25
#define YELLOW_PIN 26
#define GREEN_PIN 27

// Buzzer Pin
#define BUZZER_PIN 32

bool emergencyActive = false;
bool loraReady = false;

// Non-blocking Normal Traffic Cycle Variables
unsigned long previousMillis = 0;
int lightState = 0; // 0 = RED, 1 = GREEN, 2 = YELLOW
const unsigned long RED_DURATION = 5000;
const unsigned long GREEN_DURATION = 5000;
const unsigned long YELLOW_DURATION = 2000;

// Non-blocking Buzzer Beep Variables (beeps every 500ms during emergency)
unsigned long previousBuzzerMillis = 0;
bool buzzerState = false;
const unsigned long BEEP_INTERVAL = 500;

void setTrafficLights(bool r, bool y, bool g) {
  digitalWrite(RED_PIN, r ? HIGH : LOW);
  digitalWrite(YELLOW_PIN, y ? HIGH : LOW);
  digitalWrite(GREEN_PIN, g ? HIGH : LOW);
}

void runNormalTrafficCycle() {
  unsigned long currentMillis = millis();
  unsigned long interval = (lightState == 0) ? RED_DURATION : ((lightState == 1) ? GREEN_DURATION : YELLOW_DURATION);

  if (currentMillis - previousMillis >= interval) {
    previousMillis = currentMillis;
    lightState = (lightState + 1) % 3;

    if (lightState == 0)      setTrafficLights(true, false, false);
    else if (lightState == 1) setTrafficLights(false, false, true);
    else if (lightState == 2) setTrafficLights(false, true, false);
  }
}

void runEmergencyBuzzer() {
  unsigned long currentMillis = millis();
  if (currentMillis - previousBuzzerMillis >= BEEP_INTERVAL) {
    previousBuzzerMillis = currentMillis;
    buzzerState = !buzzerState;
    // Works for both Active Buzzers (digitalWrite) and Passive Buzzers (tone)
    if (buzzerState) {
      tone(BUZZER_PIN, 2000); // 2 kHz alert tone
    } else {
      noTone(BUZZER_PIN);
    }
  }
}

void setup() {
  Serial.begin(115200);
  delay(500);

  pinMode(RED_PIN, OUTPUT);
  pinMode(YELLOW_PIN, OUTPUT);
  pinMode(GREEN_PIN, OUTPUT);
  pinMode(BUZZER_PIN, OUTPUT);
  noTone(BUZZER_PIN);

  lightState = 0;
  previousMillis = millis();
  setTrafficLights(true, false, false);

  LoRa.setPins(LORA_SS, LORA_RST, LORA_DIO0);
  if (LoRa.begin(433E6)) {
    loraReady = true;
    Serial.println("Traffic Receiver Ready - Normal Cycle Active");
  } else {
    Serial.println("LoRa Init Failed!");
  }
}

void loop() {
  if (loraReady) {
    int packetSize = LoRa.parsePacket();
    if (packetSize) {
      String incoming = "";
      while (LoRa.available()) {
        incoming += (char)LoRa.read();
      }
      incoming.trim();

      if (incoming.length() > 0) {
        if (incoming.indexOf("EMERGENCY") >= 0 || incoming.indexOf("ACTIVE") >= 0) {
          emergencyActive = true;
          setTrafficLights(false, false, true); // Lock Solid GREEN

          if (incoming.indexOf("EMERGENCY_CORRIDOR_ACTIVE") >= 0) {
            Serial.println(incoming);
          } else {
            Serial.println("EMERGENCY_CORRIDOR_ACTIVE,18.46360,73.86820");
          }
        } 
        else if (incoming.indexOf("CLEAR") >= 0 || incoming.indexOf("STANDBY") >= 0) {
          Serial.println("CORRIDOR_CLEARED");

          if (emergencyActive) {
            emergencyActive = false;
            noTone(BUZZER_PIN); // Silence buzzer immediately
            buzzerState = false;
            lightState = 0;
            previousMillis = millis();
            setTrafficLights(true, false, false); // Resume Normal Cycle
          }
        }
      }
    }
  }

  if (emergencyActive) {
    runEmergencyBuzzer(); // Pulse buzzer alert while Green Corridor is active
  } else {
    runNormalTrafficCycle();
  }
}
