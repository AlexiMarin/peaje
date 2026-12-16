#include <ESP32Servo.h>

const int SERVO = 25, LED_V = 26, LED_R = 27;
const int CERRADA = 45, ABIERTA = 110;
Servo pluma;

void mover(int desde, int hasta) {
  int paso = desde < hasta ? 1 : -1;
  for (int a = desde; a != hasta; a += paso) { pluma.write(a); delay(10); }
  pluma.write(hasta);
}

void abrir() {
  digitalWrite(LED_R, LOW); digitalWrite(LED_V, HIGH);
  mover(CERRADA, ABIERTA);
  Serial.println("OPENED");
  delay(2000);
  mover(ABIERTA, CERRADA);
  digitalWrite(LED_V, LOW); digitalWrite(LED_R, HIGH);
  Serial.println("CLOSED");
}

void rechazar() {
  for (int i = 0; i < 3; i++) {
    digitalWrite(LED_R, LOW); delay(150);
    digitalWrite(LED_R, HIGH); delay(150);
  }
  Serial.println("DENIED");
}

void setup() {
  Serial.begin(115200);
  pinMode(LED_V, OUTPUT); pinMode(LED_R, OUTPUT);
  pluma.setPeriodHertz(50);
  pluma.attach(SERVO, 500, 2400);
  pluma.write(CERRADA);
  digitalWrite(LED_R, HIGH);
  Serial.println("READY");
}

void loop() {
  if (Serial.available()) {
    String cmd = Serial.readStringUntil('\n');
    cmd.trim();
    if (cmd == "OPEN") abrir();
    else if (cmd == "DENY") rechazar();
  }
}
