import serial
import time

PORT = 'COM5'
BAUD = 115200

print(f"🔌 Attempting to open {PORT}...")

try:
    # Open the port
    ser = serial.Serial(PORT, BAUD, timeout=3)
    print(f"✅ SUCCESS: Connected to {PORT}")
    
    # Try to read
    print("👀 Listening for data...")
    time.sleep(2) # Wait for device to reset/boot
    
    if ser.in_waiting > 0:
        data = ser.read(10)
        print(f"🎉 DATA RECEIVED: {list(data)}")
    else:
        print("⚠️ CONNECTED, BUT SILENT (No data received in 2s)")
        
    ser.close()
    print("🔌 Connection closed.")

except serial.SerialException as e:
    print(f"❌ SERIAL ERROR: {e}")
except Exception as e:
    print(f"❌ GENERAL ERROR: {e}")