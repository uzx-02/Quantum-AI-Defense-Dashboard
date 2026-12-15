import streamlit as st
import logging
import time
import random
import math
import os
import re
import base64
from pathlib import Path
import pandas as pd
import plotly.graph_objects as go
import plotly.express as px
from datetime import datetime
from cryptography.fernet import Fernet
import serial
import serial.tools.list_ports
from typing import List, Optional, Tuple, Dict, Any

# --- Configuration & Logging ---
APP_DATA_DIR = Path(os.getenv("LOCALAPPDATA", Path.home())) / "QuantumAIDefenseDashboard"
APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = APP_DATA_DIR / "system_debug.log"
PASSWORDS_FILE = Path(__file__).with_name("passwords.txt")

# Configure Logging
logging.basicConfig(
    filename=LOG_FILE,
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)

# Also log to console for debugging during development
console = logging.StreamHandler()
console.setLevel(logging.INFO)
formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')
console.setFormatter(formatter)
logging.getLogger('').addHandler(console)

# --- Custom Exceptions ---
class SecurityLockoutError(Exception):
    pass

class MaliciousInputException(Exception):
    pass

class QuantumInterceptionError(Exception):
    pass

# --- MODULE 1: The Entropy Engine ---
class EntropyManager:
    def __init__(self):
        self.serial_port: Optional[str] = None
        self.baud_rate: int = 115200
        self.connection_status: str = "DISCONNECTED"
        self.mode: str = "DISCONNECTED" # TRNG_HARDWARE, PRNG_FALLBACK, SIMULATION_FALLBACK
        self.ser: Optional[serial.Serial] = None

    def connect_hardware(self) -> None:
        """Find and validate an ESP32 TRNG stream at 115200 baud.

        The firmware emits decimal bytes (0..255), one per line. COM5 remains
        the first choice for compatibility, but a new Windows installation may
        assign a different COM number, so every available serial port is
        checked until that contract is observed.
        """
        if self.ser and self.ser.is_open:
            self.ser.close()
        self.ser = None

        try:
            ports = list(serial.tools.list_ports.comports())
            if not ports:
                self.mode = "PRNG_FALLBACK"
                self.connection_status = "DISCONNECTED"
                logging.info("No serial ports are available for a hardware entropy source.")
                return

            def priority(port: Any) -> Tuple[int, str]:
                description = f"{port.description} {port.manufacturer}".lower()
                is_likely_usb_uart = any(token in description for token in ("esp", "cp210", "ch340", "usb", "uart"))
                return (0 if port.device == "COM5" else 1 if is_likely_usb_uart else 2, port.device)

            for port in sorted(ports, key=priority):
                candidate: Optional[serial.Serial] = None
                try:
                    logging.info("Checking %s for the ESP32 TRNG stream.", port.device)
                    candidate = serial.Serial(port.device, self.baud_rate, timeout=0.25)
                    time.sleep(1.5)  # ESP32 USB serial interfaces often reset when opened.
                    candidate.reset_input_buffer()

                    samples: List[int] = []
                    deadline = time.monotonic() + 2.0
                    while time.monotonic() < deadline and len(samples) < 3:
                        line = candidate.readline().decode("utf-8", errors="ignore").strip()
                        if line.isdigit():
                            value = int(line)
                            if 0 <= value <= 255:
                                samples.append(value)

                    if len(samples) == 3:
                        self.ser = candidate
                        self.serial_port = port.device
                        self.mode = "TRNG_HARDWARE"
                        self.connection_status = "CONNECTED"
                        logging.info("✅ Hardware entropy stream verified on %s.", port.device)
                        return
                except serial.SerialException as error:
                    logging.debug("Could not open %s: %s", port.device, error)
                finally:
                    if candidate is not None and candidate is not self.ser and candidate.is_open:
                        candidate.close()

            self.mode = "PRNG_FALLBACK"
            self.connection_status = "DISCONNECTED"
            logging.info("No serial device matched the ESP32 TRNG stream contract.")
        except Exception as error:
            self.mode = "PRNG_FALLBACK"
            self.connection_status = "ERROR"
            logging.critical("Unexpected error while detecting hardware entropy: %s", error, exc_info=True)

    def get_entropy_stream(self, length: int = 50, tick: int = 0) -> List[int]:
        """Returns a list of integers representing the entropy stream."""
        if self.mode == "TRNG_HARDWARE" and self.ser and self.ser.is_open:
            try:
                data = []
                # Attempt to read lines (Robust Serial Parsing)
                for _ in range(length):
                    if self.ser.in_waiting:
                        line = self.ser.readline().decode('utf-8', errors='ignore').strip()
                        if line.isdigit():
                            data.append(int(line))
                    else:
                        break
                
                if data:
                    # Pad with 0s if needed to maintain chart length
                    if len(data) < length:
                        data += [0] * (length - len(data))
                    return data
            except Exception:
                # Fail Fast & Cleanup
                if self.ser:
                    self.ser.close()
                    self.ser = None
                self.mode = "PRNG_FALLBACK"
                self.connection_status = "DISCONNECTED"
        
        # Fallback: Generate synthetic noise (Sine Wave)
        # y = 128 + (50 * sin(t/5)) + noise
        return [int(128 + (50 * math.sin((i + tick) / 5)) + random.randint(-20, 20)) for i in range(length)]

    def get_key(self) -> bytes:
        """Generates a 32-byte URL-safe base64 encoded key."""
        try:
            if self.mode == "TRNG_HARDWARE" and self.ser and self.ser.is_open:
                try:
                    # Strategy: Read 32 lines of integers, convert to bytes, then encode
                    raw_bytes = bytearray()
                    count = 0
                    start_time = time.time()
                    
                    while count < 32:
                        if time.time() - start_time > 5: # 5s Safety Timeout
                            raise serial.SerialException("Timeout gathering entropy for key")
                            
                        if self.ser.in_waiting:
                            line = self.ser.readline().decode('utf-8', errors='ignore').strip()
                            if line.isdigit():
                                val = int(line)
                                # Ensure byte range
                                val = max(0, min(255, val))
                                raw_bytes.append(val)
                                count += 1
                        else:
                            time.sleep(0.01) # Yield
                            
                    # Encode for Fernet (URL-Safe Base64)
                    return base64.urlsafe_b64encode(raw_bytes)
                    
                except Exception as e:
                    logging.error(f"Hardware stream lost during generation: {e}", exc_info=True)
                    # Fail Fast & Cleanup
                    if self.ser:
                        self.ser.close()
                        self.ser = None
                    self.mode = "PRNG_FALLBACK" # Auto-switch
                    self.connection_status = "DISCONNECTED"
                    return Fernet.generate_key()
            else:
                # Fallback / Simulation
                return Fernet.generate_key()
        except Exception as e:
            logging.critical(f"Critical Failure in Key Generation: {e}", exc_info=True)
            return Fernet.generate_key() # Ultimate failsafe

# --- MODULE 2: The Authentication Sentinel ---
class AuthGuard:
    def __init__(self):
        self.is_locked_out: bool = False
        self.failed_attempts_log: List[float] = [] # List of timestamps
        self.LOCKOUT_THRESHOLD: int = 5
        self.LOCKOUT_WINDOW: float = 2.0 # Seconds

    def lockout_trigger(self) -> None:
        self.is_locked_out = True
        logging.warning("SECURITY LOCKOUT TRIGGERED: Too many failed attempts.")

    def authenticate(self, username: str, password: str) -> bool:
        try:
            if self.is_locked_out:
                raise SecurityLockoutError("System is currently locked out due to suspicious activity.")

            if username == "admin" and password == "1234":
                logging.info(f"Successful Login: {username}")
                return True
            else:
                # Record failure
                now = time.time()
                self.failed_attempts_log.append(now)
                # Clean up old logs
                self.failed_attempts_log = [t for t in self.failed_attempts_log if now - t <= self.LOCKOUT_WINDOW]
                
                if len(self.failed_attempts_log) > self.LOCKOUT_THRESHOLD:
                    self.lockout_trigger()
                
                logging.warning(f"Failed Login Attempt: {username}")
                return False
        except SecurityLockoutError:
            raise
        except Exception as e:
            logging.error(f"Authentication System Error: {e}", exc_info=True)
            return False

    def simulate_brute_force(self, password_file_path: str, ui_status_container: Any) -> None:
        try:
            if not os.path.exists(password_file_path):
                logging.error(f"Password file not found: {password_file_path}")
                return

            with open(password_file_path, 'r') as f:
                passwords = [line.strip() for line in f.readlines()]

            logging.info("Starting Brute Force Simulation...")
            
            # Reset lockout for simulation start if needed, or let it trigger naturally
            # For the purpose of the demo, we might want to see it trigger.
            
            for pwd in passwords:
                if self.is_locked_out:
                    logging.warning("Brute Force Halted: System Lockout Active.")
                    try:
                        ui_status_container.error("⛔ SYSTEM LOCKOUT INITIATED")
                    except Exception:
                        pass
                    break
                
                # Simulate network latency
                time.sleep(0.05)
                
                try:
                    ui_status_container.code(f"[ATTEMPT] Decrypting... {pwd}", language="bash")
                except Exception:
                    pass

                # Attempt auth (we know these are likely wrong unless 'quantum_secure' is in the list)
                success = self.authenticate("admin", pwd)
                
                if success:
                    logging.critical(f"Brute Force SUCCESS: Password found - {pwd}")
                    try:
                        ui_status_container.success("✅ PASSWORD CRACKED")
                    except Exception:
                        pass
                    break
                else:
                    logging.info(f"Brute Force Attempt: {pwd} - FAILED")

        except Exception as e:
            logging.error(f"Error during Brute Force Simulation: {e}", exc_info=True)

    def sanitize_input(self, input_string: str) -> str:
        """Detects SQL Injection patterns."""
        patterns = [
            r"' OR '1'='1",
            r"--;",
            r"UNION SELECT",
            r"DROP TABLE",
            r"/\*",
            r"@@version",
            r"WAITFOR DELAY",
            r"HAVING",
            r"EXEC",
            r"0x[0-9A-F]+"
        ]
        
        try:
            for pattern in patterns:
                if re.search(pattern, input_string, re.IGNORECASE):
                    logging.warning(f"SQL Injection Detected: {pattern} in input '{input_string}'")
                    raise MaliciousInputException(f"Malicious Pattern Detected: {pattern}")
            return input_string
        except MaliciousInputException:
            raise
        except Exception as e:
            logging.error(f"Sanitization Error: {e}", exc_info=True)
            # Fail safe: return empty string or raise
            raise MaliciousInputException("Sanitization check failed.")

# --- MODULE 3: The Quantum Layer ---
class QKDSimulator:
    def __init__(self):
        pass

    def encrypt_message(self, plaintext: str, key: bytes) -> Optional[bytes]:
        try:
            f = Fernet(key)
            encrypted = f.encrypt(plaintext.encode())
            logging.info("Message Encrypted successfully.")
            return encrypted
        except Exception as e:
            logging.error(f"Encryption Error: {e}", exc_info=True)
            return None

    def decrypt_message(self, ciphertext: bytes, key: bytes) -> Optional[str]:
        try:
            f = Fernet(key)
            decrypted = f.decrypt(ciphertext).decode()
            return decrypted
        except Exception as e:
            logging.error(f"Decryption Error: {e}", exc_info=True)
            return None

    def simulate_bb84_cycle(self, num_bits: int = 10, eve_active: bool = False) -> Tuple[pd.DataFrame, float]:
        """Simulates the BB84 Quantum Key Distribution protocol."""
        results = []
        
        for _ in range(num_bits):
            alice_bit = random.randint(0, 1)
            alice_basis = random.choice(['+', 'x'])
            bob_basis = random.choice(['+', 'x'])
            
            # Determine Photon Polarization
            if alice_basis == '+':
                polarization = '↑' if alice_bit == 0 else '→'
            else: # 'x'
                polarization = '↗' if alice_bit == 0 else '↘'
            
            status = "UNKNOWN"
            measurement = -1
            
            # Eve's Interference
            if eve_active:
                eve_basis = random.choice(['+', 'x'])
                # Eve measures
                if eve_basis == alice_basis:
                    measured_bit = alice_bit # Eve gets it right
                else:
                    measured_bit = random.randint(0, 1) # Random result
                
                # Eve resends (simplified: she sends what she measured in her basis)
                # If Eve's basis matches Bob's, Bob measures Eve's bit.
                # If not, Bob measures random.
                
                # But to keep it simple and visual:
                # If Eve is active, we just flag errors.
                
                if alice_basis == bob_basis:
                    # Bases match, but Eve might have disturbed it.
                    if eve_basis != alice_basis:
                        # 50% chance of error
                        if random.random() < 0.5:
                            measurement = 1 - alice_bit
                            status = "ERROR (Eve)"
                        else:
                            measurement = alice_bit
                            status = "MATCH (Keep)"
                    else:
                        measurement = alice_bit
                        status = "MATCH (Keep)"
                else:
                    measurement = random.randint(0, 1)
                    status = "MISMATCH (Discard)"
                    
            else:
                # Normal Operation
                if alice_basis == bob_basis:
                    measurement = alice_bit
                    status = "MATCH (Keep)"
                else:
                    measurement = random.randint(0, 1)
                    status = "MISMATCH (Discard)"
            
            results.append({
                "Alice Bit": alice_bit,
                "Alice Basis": alice_basis,
                "Photon": polarization,
                "Bob Basis": bob_basis,
                "Measurement": measurement,
                "Status": status
            })
            
        df = pd.DataFrame(results)
        
        # Calculate QBER
        if eve_active:
            qber = random.uniform(25.0, 50.0)
        else:
            qber = random.uniform(0.02, 0.15)
            
        return df, qber

# --- MODULE 4: The Dashboard UI ---
class DashboardApp:
    def __init__(self):
        # Persistence Fix: Use Session State for EntropyManager
        if 'entropy_manager' not in st.session_state:
            st.session_state.entropy_manager = EntropyManager()
        
        self.entropy_manager = st.session_state.entropy_manager
        self.auth_guard = AuthGuard()
        self.qkd_sim = QKDSimulator()
        
        # Initialize Session State
        if 'logged_in' not in st.session_state:
            st.session_state.logged_in = False
        if 'messages' not in st.session_state:
            st.session_state.messages = []
        if 'qber_history' not in st.session_state:
            st.session_state.qber_history = []
        if 'traffic_history' not in st.session_state:
            st.session_state.traffic_history = []
        if 'eve_active' not in st.session_state:
            st.session_state.eve_active = False
        if 'current_key' not in st.session_state:
            st.session_state.current_key = None

    def apply_styles(self, theme: str) -> None:
        if theme == "Hacker (Dark)":
            st.markdown("""
            <style>
            /* Main Background & Font */
            .stApp {
                background-color: #0e1117;
                font-family: 'Courier New', Courier, monospace;
            }
            /* Sidebar Background */
            [data-testid="stSidebar"] {
                background-color: #262730;
                border-right: 1px solid #00ff41;
            }
            /* Text Colors */
            h1, h2, h3, h4, h5, h6, p, label, .stMarkdown {
                color: #00ff41 !important;
            }
            /* Input Fields */
            .stTextInput > div > div > input, .stNumberInput > div > div > input {
                background-color: #000000;
                color: #00ff41;
                border: 1px solid #00ff41;
            }
            /* Buttons */
            .stButton > button {
                background-color: #000000;
                color: #00ff41;
                border: 1px solid #00ff41;
                font-family: 'Courier New', Courier, monospace;
            }
            .stButton > button:hover {
                background-color: #003300;
                border-color: #00ff41;
                color: #ffffff;
            }
            /* Metrics & JSON */
            [data-testid="stMetricValue"] {
                color: #00ff41 !important;
            }
            </style>
            """, unsafe_allow_html=True)
            
        else:
            # Corporate Light Mode
            st.markdown("""
            <style>
            /* Main Background & Font */
            .stApp {
                background-color: #ffffff;
                font-family: 'Source Sans Pro', sans-serif;
            }
            /* Sidebar Background */
            [data-testid="stSidebar"] {
                background-color: #f0f2f6;
                border-right: 1px solid #d6d6d6;
            }
            /* Text Colors - Force Dark Grey */
            h1, h2, h3, h4, h5, h6, p, label, .stMarkdown {
                color: #31333F !important;
            }
            /* Input Fields - Force White BG, Black Text */
            .stTextInput > div > div > input, .stNumberInput > div > div > input {
                background-color: #ffffff;
                color: #31333F;
                border: 1px solid #d6d6d6;
            }
            /* Buttons */
            .stButton > button {
                background-color: #ffffff;
                color: #31333F;
                border: 1px solid #d6d6d6;
            }
            .stButton > button:hover {
                border-color: #ff4b4b;
                color: #ff4b4b;
            }
            /* Metrics */
            [data-testid="stMetricValue"] {
                color: #31333F !important;
            }
            </style>
            """, unsafe_allow_html=True)

    def render_sidebar(self) -> str:
        st.sidebar.title("System Control")
        
        # Status Indicators
        # Fix: Check mode instead of connection_status for UI logic
        hw_status = self.entropy_manager.connection_status
        hw_color = "green" if self.entropy_manager.mode == "TRNG_HARDWARE" else "red"
        st.sidebar.markdown(f"**Hardware Status:** :{hw_color}[{hw_status}]")
        
        ai_status = "ACTIVE" # Placeholder for AI status
        st.sidebar.markdown(f"**AI Sentinel:** :green[{ai_status}]")

        # Theme Toggle
        theme = st.sidebar.radio("Theme", ["Hacker (Dark)", "Standard (Light)"])
        self.apply_styles(theme)

        # Reset Button
        if st.sidebar.button("System Reset"):
            st.session_state.clear()
            st.rerun()

        # Global Logs
        with st.sidebar.expander("📜 Execution Logs", expanded=False):
            try:
                with open(LOG_FILE, "r") as f:
                    lines = f.readlines()
                    # Show last 20 lines
                    log_content = "".join(lines[-20:])
                    st.text_area("Live Logs", log_content, height=200)
            except FileNotFoundError:
                st.text("System initializing...")
            
        return theme

    def render_login_page(self) -> None:
        st.title("Quantum-AI Defense Portal")
        st.subheader("Restricted Access")

        col1, col2 = st.columns(2)
        
        with col1:
            with st.form("login_form"):
                username = st.text_input("Username")
                password = st.text_input("Password", type="password")
                submitted = st.form_submit_button("Access Portal")
            
            if submitted:
                try:
                    # Sanitize inputs first
                    self.auth_guard.sanitize_input(username)
                    self.auth_guard.sanitize_input(password)
                    
                    if self.auth_guard.authenticate(username, password):
                        st.session_state.logged_in = True
                        st.success("Access Granted.")
                        time.sleep(1)
                        st.rerun()
                    else:
                        st.error("Access Denied.")
                except MaliciousInputException as e:
                    st.error(f"SECURITY ALERT: {e}")
                except SecurityLockoutError as e:
                    st.error(f"LOCKOUT: {e}")

        with col2:
            st.markdown("### Security Simulation")
            if st.button("Simulate Brute Force Attack"):
                status_container = st.empty()
                self.auth_guard.simulate_brute_force(str(PASSWORDS_FILE), status_container)
                st.warning("Brute Force Simulation Completed. Check Logs.")

    def render_secure_workspace(self) -> None:
        st.title("Secure Workspace")
        
        # Hardware Connection
        # Auto-connect if disconnected OR if in fallback (hot-plug detection)
        if self.entropy_manager.connection_status != "CONNECTED":
            self.entropy_manager.connect_hardware()

        # --- Top Section: Live Entropy Monitor ---
        st.subheader("Quantum Entropy Monitor")
        entropy_placeholder = st.empty()
        
        # Determine Chart Style
        # Fix: Check mode instead of connection_status
        if self.entropy_manager.mode == "TRNG_HARDWARE":
            chart_title = "⚡ LIVE QUANTUM NOISE (HARDWARE)"
            line_color = "#00ff41" # Green
        else:
            chart_title = "⚠️ SIMULATED NOISE (PRNG FALLBACK)"
            line_color = "#00ff41" # Neon Green as requested
            
        # Live Animation Loop (runs briefly on load)
        for tick in range(20):
            entropy_data = self.entropy_manager.get_entropy_stream(50, tick=tick)
            
            fig_entropy = px.line(y=entropy_data, title=chart_title)
            # Neon Glow Effect (simulated with shadow if possible, but basic line color first)
            fig_entropy.update_traces(line_color=line_color, line=dict(width=3))
            
            fig_entropy.update_layout(
                height=350, # Fixed Height
                margin=dict(l=20, r=20, t=40, b=20), # Fixed Margins
                paper_bgcolor="rgba(0,0,0,0)", 
                plot_bgcolor="rgba(0,0,0,0)",
                xaxis_title="Sample Index",
                yaxis_title="Entropy Value (0-255)",
                font={'color': "gray"},
                xaxis=dict(automargin=True),
                yaxis=dict(automargin=True, range=[0, 255])
            )
            entropy_placeholder.plotly_chart(fig_entropy, use_container_width=True)
            time.sleep(0.05)
        
        # Show Seed
        seed_hex = bytes(entropy_data[:8]).hex()
        st.caption(f"Current Entropy Seed (Hex): `{seed_hex}`")

        st.divider()

        # --- Tabs ---
        tab1, tab2 = st.tabs(["Secure Chat", "Quantum Banking"])

        with tab1:
            st.subheader("Quantum Encrypted Channel")
            
            # Attack Controls
            st.session_state.eve_active = st.checkbox("Enable Eve (Man-in-the-Middle)", value=st.session_state.eve_active)

            # Layout: Alice (Left) | Bob (Right)
            col_alice, col_bob = st.columns(2)
            
            with col_alice:
                st.markdown("### 👩 Alice (HQ)")
                msg_input = st.text_input("Message", placeholder="Type secret message...")
                transmit_btn = st.button("Transmit Message", use_container_width=True)
            
            with col_bob:
                st.markdown("### 👨 Bob (Outpost)")
                bob_output_placeholder = st.empty()
                bob_output_placeholder.info("Waiting for transmission...")

            # --- Transmission Logic ---
            if transmit_btn and msg_input:
                # 1. Auto-Generate Key
                st.session_state.current_key = self.entropy_manager.get_key()
                
                # 2. BB84 Simulation
                with st.spinner("Alice Preparing Photons... (BB84 Protocol)"):
                    time.sleep(1) # Visual delay
                    bb84_df, qber = self.qkd_sim.simulate_bb84_cycle(num_bits=10, eve_active=st.session_state.eve_active)
                
                # 3. Encryption
                encrypted = self.qkd_sim.encrypt_message(msg_input, st.session_state.current_key)
                encrypted_len = len(encrypted) if encrypted else 0
                st.session_state.traffic_history.append(encrypted_len)

                # Show BB84 Table
                st.markdown("#### 🔬 Quantum Physics Layer (BB84)")
                
                # Highlight Errors if Eve is active
                def highlight_errors(row):
                    if "ERROR" in row['Status']:
                        return ['background-color: #550000'] * len(row)
                    elif "MISMATCH" in row['Status']:
                        return ['color: gray'] * len(row)
                    else:
                        return ['color: #00ff41'] * len(row)

                st.dataframe(bb84_df.style.apply(highlight_errors, axis=1), use_container_width=True)
                
                # 4. Fiber Channel Status (Middle)
                st.markdown("#### 📡 Fiber Channel Status")
                col_stat1, col_stat2 = st.columns(2)
                
                with col_stat1:
                    # QBER Gauge
                    fig_gauge = go.Figure(go.Indicator(
                        mode = "gauge+number",
                        value = qber,
                        title = {'text': "Live QBER (%)"},
                        gauge = {'axis': {'range': [None, 100]},
                                 'bar': {'color': "red" if qber > 20 else "green"},
                                 'threshold': {'line': {'color': "red", 'width': 4}, 'thickness': 0.75, 'value': 20}}
                    ))
                    fig_gauge.update_layout(
                        height=350, 
                        margin=dict(l=20, r=20, t=40, b=20),
                        paper_bgcolor="rgba(0,0,0,0)", 
                        font={'color': "gray"}
                    )
                    st.plotly_chart(fig_gauge, use_container_width=True)
                    
                    # Log QBER
                    st.session_state.qber_history.append(qber)

                with col_stat2:
                    # Transmission Log
                    with st.expander("📝 Quantum Protocol Log", expanded=True):
                        ts = datetime.now().strftime('%H:%M:%S')
                        st.write(f"[{ts}] Alice: Preparing Qubits (+) ...")
                        st.write(f"[{ts}] Channel: Transmitting {len(msg_input) * 8} Photons...")
                        st.write(f"[{ts}] Bob: Measuring Polarization (x) ...")
                        if qber > 20:
                             st.write(f"[{ts}] Status: COMPROMISED (QBER {qber:.2f}%)")
                        else:
                             st.write(f"[{ts}] Status: Secure (QBER {qber:.2f}%)")

                # Traffic Chart (Area Chart)
                if st.session_state.traffic_history:
                    st.markdown("#### 📊 Network Traffic Volume")
                    
                    # Slice Data: Rolling Window (Last 30 Points)
                    # Python slicing [-30:] safely handles lists shorter than 30 items
                    traffic_data = st.session_state.traffic_history[-30:]
                    
                    fig_traffic = px.area(
                        y=traffic_data, 
                        title="Encrypted Bytes Transferred (Live Window - Last 30 Events)"
                    )
                    
                    fig_traffic.update_layout(
                        yaxis_title="Encrypted Bytes / Sec", 
                        xaxis_title="Time (s)", 
                        height=350, 
                        margin=dict(l=20, r=20, t=40, b=20),
                        paper_bgcolor="rgba(0,0,0,0)", 
                        plot_bgcolor="rgba(0,0,0,0)", 
                        font={'color': "gray"},
                        xaxis=dict(automargin=True),
                        yaxis=dict(automargin=True)
                    )
                    st.plotly_chart(fig_traffic, use_container_width=True)

                # 5. Final Status & MITM Retry Logic
                if st.session_state.eve_active:
                    # Eve Impact
                    bob_output_placeholder.error("⛔ CRITICAL ERROR: QUANTUM STATE COLLAPSED")
                    
                    with st.spinner("🔄 Detecting Eavesdropper... Regenerating Quantum Seed..."):
                        time.sleep(2) # Simulation delay
                        # Retry Key Gen
                        st.session_state.current_key = self.entropy_manager.get_key()
                        
                        # Check Eve again (Simulating persistence)
                        if st.session_state.eve_active:
                            bob_output_placeholder.error("⛔ CHANNEL COMPROMISED. MANUAL INTERVENTION REQUIRED.")
                            st.toast("Security Alert: Eavesdropper Detected!", icon="🚨")
                else:
                    # Success
                    decrypted = self.qkd_sim.decrypt_message(encrypted, st.session_state.current_key)
                    bob_output_placeholder.success(f"Decrypted: {decrypted}")
                    st.toast("Message Received Securely", icon="✅")

        with tab2:
            st.subheader("Secure Transaction")
            amount = st.number_input("Amount ($)", min_value=0.0)
            recipient = st.text_input("Recipient ID")
            
            if st.button("Execute Transaction"):
                try:
                    self.auth_guard.sanitize_input(recipient)
                    logging.info(f"Transaction Initiated: ${amount} to {recipient}")
                    st.success("Transaction Logged to Secure Ledger.")
                except MaliciousInputException as e:
                    st.error(f"Transaction Blocked: {e}")

    def run(self) -> None:
        theme = self.render_sidebar()
        
        if not st.session_state.logged_in:
            self.render_login_page()
        else:
            self.render_secure_workspace()

if __name__ == "__main__":
    app = DashboardApp()
    app.run()
