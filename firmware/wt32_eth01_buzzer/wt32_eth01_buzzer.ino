#include <WiFi.h>
#include <ETH.h>
#include <WiFiUdp.h>
#include <ArduinoOTA.h>

// =====================================================================
// CHANGE THIS FOR EACH BOX: 1 = Red Team, 2 = Yellow Team, 3 = Green Team
// =====================================================================
const int TEAM_ID = 1; 
// =====================================================================

// WT32-ETH01 v1.4 LAN8720 Ethernet Pin Definitions
#define ETH_PHY_TYPE  ETH_PHY_LAN8720
#define ETH_PHY_ADDR  1
#define ETH_PHY_MDC   23
#define ETH_PHY_MDIO  18
#define ETH_PHY_POWER 16
#define ETH_CLK_MODE  ETH_CLOCK_GPIO0_IN

// Buzzer & LED Pins (Safe pins that don't clash with Ethernet)
const int PIN_BUTTON = 14; // Right header -> Microswitch 'NO' (Wire 'COM' to GND)
const int PIN_LED    = 4;  // Left header  -> Transistor Base/Gate (or LED + via resistor)

// Static IP Configuration
// Team 1 = 192.168.10.101 | Team 2 = 192.168.10.102 | Team 3 = 192.168.10.103
IPAddress local_ip(192, 168, 10, 100 + TEAM_ID);
IPAddress gateway(192, 168, 10, 1);
IPAddress subnet(255, 255, 255, 0);
IPAddress pi_ip(192, 168, 10, 10); // Raspberry Pi's Static IP
const int UDP_PORT = 5005;

WiFiUDP udp;
bool eth_connected = false;
bool lastButtonState = HIGH;
unsigned long lastDebounceTime = 0;

// Network Event Handler (Works on both ESP32 Core v2.x and v3.x)
void onEthEvent(arduino_event_id_t event) {
  switch (event) {
    case ARDUINO_EVENT_ETH_START:
      ETH.setHostname(("QuizBuzzer-Team" + String(TEAM_ID)).c_str());
      break;
    case ARDUINO_EVENT_ETH_GOT_IP:
      Serial.print("Ethernet Connected! IP Address: ");
      Serial.println(ETH.localIP());
      eth_connected = true;
      break;
    case ARDUINO_EVENT_ETH_DISCONNECTED:
      Serial.println("Ethernet Cable Unplugged!");
      eth_connected = false;
      break;
    default:
      break;
  }
}

void setup() {
  Serial.begin(115200);
  delay(200);
  Serial.println("\n--- Starting Quiz Buzzer Team " + String(TEAM_ID) + " ---");

  pinMode(PIN_BUTTON, INPUT_PULLUP);
  pinMode(PIN_LED, OUTPUT);
  digitalWrite(PIN_LED, LOW);

  // Start Ethernet (Handles both ESP32 board manager v2.x and v3.x automatically)
  WiFi.onEvent(onEthEvent);
  #if ESP_ARDUINO_VERSION >= ESP_ARDUINO_VERSION_VAL(3, 0, 0)
    ETH.begin(ETH_PHY_TYPE, ETH_PHY_ADDR, ETH_PHY_MDC, ETH_PHY_MDIO, ETH_PHY_POWER, ETH_CLK_MODE);
  #else
    ETH.begin(ETH_PHY_ADDR, ETH_PHY_POWER, ETH_PHY_MDC, ETH_PHY_MDIO, ETH_PHY_TYPE, ETH_CLK_MODE);
  #endif
  
  ETH.config(local_ip, gateway, subnet);
  udp.begin(UDP_PORT);

  // Enable Over-The-Air (OTA) Updates over Ethernet
  String hostname = "QuizBuzzer-Team" + String(TEAM_ID);
  ArduinoOTA.setHostname(hostname.c_str());
  ArduinoOTA.begin();

  // Boot-up LED Self-Test: Blinks N times matching the TEAM_ID (1, 2, or 3 blinks!)
  for (int i = 0; i < TEAM_ID; i++) {
    digitalWrite(PIN_LED, HIGH);
    delay(200);
    digitalWrite(PIN_LED, LOW);
    delay(200);
  }
}

void loop() {
  // Listen for future code updates over the Ethernet cable
  ArduinoOTA.handle();

  // 1. Check for Button Press (Active LOW, 50ms debounce)
  bool reading = digitalRead(PIN_BUTTON);
  
  if (reading == LOW && lastButtonState == HIGH && (millis() - lastDebounceTime > 50)) {
    lastDebounceTime = millis();
    Serial.println("BUTTON PRESSED! Sending UDP packet to Pi...");

    // Send instant UDP packet to Raspberry Pi
    udp.beginPacket(pi_ip, UDP_PORT);
    udp.print("BUZZ:" + String(TEAM_ID));
    udp.endPacket();

    // BENCH TEST FEATURE: If Ethernet isn't plugged into the switch yet,
    // briefly flash the LED when pressed so you can test your wiring on the desk!
    if (!eth_connected) {
      digitalWrite(PIN_LED, HIGH);
      delay(100);
      digitalWrite(PIN_LED, LOW);
    }
  }
  lastButtonState = reading;

  // 2. Listen for LED commands from Raspberry Pi ("LED:1", "LED:0", or "BLINK")
  int packetSize = udp.parsePacket();
  if (packetSize) {
    char buf[16];
    int len = udp.read(buf, 15);
    buf[len] = 0;
    String cmd = String(buf);
    cmd.trim();

    if (cmd == "LED:1") {
      digitalWrite(PIN_LED, HIGH);
    } 
    else if (cmd == "LED:0") {
      digitalWrite(PIN_LED, LOW);
    } 
    else if (cmd == "BLINK") {
      for (int i = 0; i < 5; i++) {
        digitalWrite(PIN_LED, HIGH); delay(80);
        digitalWrite(PIN_LED, LOW);  delay(80);
      }
    }
  }
}
