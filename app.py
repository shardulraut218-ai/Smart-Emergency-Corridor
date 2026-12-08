import os
import sys
import random
import sqlite3
import threading
from datetime import datetime
import tkinter as tk
from tkinter import messagebox, ttk
import serial
import serial.tools.list_ports

# ==========================================
# 1. ECLIPSE SUMO TraCI INTEGRATION LAYER
# ==========================================
try:
    if 'SUMO_HOME' in os.environ:
        tools = os.path.join(os.environ['SUMO_HOME'], 'tools')
        sys.path.append(tools)
        import traci
        SUMO_AVAILABLE = True
    else:
        SUMO_AVAILABLE = False
except ImportError:
    SUMO_AVAILABLE = False

class SumoTrafficController:
    def __init__(self):
        self.is_connected = False
        self.active_tls_ids = []
        self.active_ambulance_id = "PATROL_AMBULANCE_01"
        self.emergency_active = False
        self.route_counter = 0
        self.on_corridor_completed = None

    def establish_v2i_connection(self):
        if not SUMO_AVAILABLE:
            print("[SUMO] SUMO_HOME not found. Running in hardware-only mode.")
            return False
        try:
            config_file = "osm.sumocfg" if os.path.exists("osm.sumocfg") else "map.sumocfg"
            if not os.path.exists(config_file):
                print("[SUMO] Config file not found.")
                return False
            
            traci.start(["sumo-gui", "-c", config_file, "--start"])
            self.is_connected = True
            
            self.active_tls_ids = list(traci.trafficlight.getIDList())
            print(f"[SUMO] Connected! Loaded {len(self.active_tls_ids)} signals.")
            
            # Place permanent hospital markers and start Standby Patrol
            self.draw_hospital_markers()
            self.ensure_patrol_ambulance()
            return True
        except Exception as e:
            print(f"[SUMO] Startup Error: {e}")
            self.is_connected = False
            return False

    def draw_hospital_markers(self):
        """Places permanent labeled hospital markers on the SUMO-GUI map."""
        if not self.is_connected or not SUMO_AVAILABLE:
            return
        try:
            conn = sqlite3.connect("smart_corridor.db")
            cursor = conn.cursor()
            cursor.execute("SELECT DISTINCT name, lat, lon FROM hospitals")
            hospitals = cursor.fetchall()
            conn.close()

            for name, lat, lon in hospitals:
                x, y = traci.simulation.convertGeo(lon, lat, fromGeo=True)
                poi_id = f"[HOSPITAL] {name}"
                if poi_id not in traci.poi.getIDList():
                    traci.poi.add(
                        poiID=poi_id,
                        x=x,
                        y=y,
                        color=(0, 180, 255, 255),
                        poiType="HOSPITAL",
                        layer=10,
                        width=25,
                        height=25
                    )
        except Exception as e:
            print(f"[SUMO POI Notice] {e}")

    def ensure_patrol_ambulance(self):
        """Maintains random city-wide patrol in Standby Mode and auto-resets when an emergency trip finishes."""
        if not self.is_connected or not SUMO_AVAILABLE:
            return
        try:
            if "emergency_amb" not in traci.vehicletype.getIDList():
                traci.vehicletype.copy("DEFAULT_VEHTYPE", "emergency_amb")
                traci.vehicletype.setVehicleClass("emergency_amb", "emergency")
                traci.vehicletype.setShapeClass("emergency_amb", "emergency")

            # Runs ONLY when the ambulance finishes its route and leaves the map
            if self.active_ambulance_id not in traci.vehicle.getIDList():
                if self.emergency_active:
                    self.emergency_active = False
                    for tls_id in self.active_tls_ids:
                        traci.trafficlight.setProgram(tls_id, "0")
                    if self.on_corridor_completed:
                        self.on_corridor_completed(keep_lock=True)

                # Pick a random multi-road route across the Pune map for realistic city-wide patrol
                valid_routes = [r for r in traci.route.getIDList() if len(traci.route.getEdges(r)) >= 6]
                chosen_edges = traci.route.getEdges(random.choice(valid_routes)) if valid_routes else []

                if chosen_edges:
                    self.route_counter += 1
                    route_id = f"PATROL_ROUTE_{self.route_counter}"
                    traci.route.add(route_id, chosen_edges)
                    traci.vehicle.add(vehID=self.active_ambulance_id, routeID=route_id, typeID="emergency_amb")
                    
                    # Always spawn in White Standby Patrol Mode (obeys red lights)
                    traci.vehicle.setColor(self.active_ambulance_id, (255, 255, 255, 255))
                    traci.vehicle.setSpeedMode(self.active_ambulance_id, 31)
                    traci.vehicle.setMaxSpeed(self.active_ambulance_id, 8.0)
                    
                    traci.gui.trackVehicle("View #0", self.active_ambulance_id)
                    traci.gui.setZoom("View #0", 250)
        except Exception as e:
            print(f"[SUMO Patrol Notice] {e}")

    def trigger_dynamic_green_corridor(self, route_junctions, hospital_info=None, is_new_dispatch=True):
        if not self.is_connected or not SUMO_AVAILABLE:
            return "Active (Physical Hardware Sync)"
        try:
            self.emergency_active = True

            # 1. Preempt all city traffic lights to GREEN
            targets = self.active_tls_ids if self.active_tls_ids else route_junctions
            for tls_id in targets:
                current_state = traci.trafficlight.getRedYellowGreenState(tls_id)
                traci.trafficlight.setRedYellowGreenState(tls_id, "G" * len(current_state))
            
            # 2. ONLY spawn a fresh Red Ambulance on the FIRST packet of a new dispatch
            if is_new_dispatch:
                if self.active_ambulance_id in traci.vehicle.getIDList():
                    traci.vehicle.remove(self.active_ambulance_id)

                start_edge, _, _ = traci.simulation.convertRoad(73.8682, 18.4636, isGeo=True)
                dest_lat = hospital_info["lat"] if hospital_info else 18.4882
                dest_lon = hospital_info["lon"] if hospital_info else 73.8895
                dest_edge, _, _ = traci.simulation.convertRoad(dest_lon, dest_lat, isGeo=True)

                route_info = traci.simulation.findRoute(start_edge, dest_edge)
                if not route_info or len(route_info.edges) == 0:
                    valid_routes = [r for r in traci.route.getIDList() if len(traci.route.getEdges(r)) >= 6]
                    chosen_edges = traci.route.getEdges(random.choice(valid_routes)) if valid_routes else []
                else:
                    chosen_edges = route_info.edges

                if chosen_edges:
                    self.route_counter += 1
                    route_id = f"EMERG_ROUTE_{self.route_counter}"
                    traci.route.add(route_id, chosen_edges)
                    traci.vehicle.add(vehID=self.active_ambulance_id, routeID=route_id, typeID="emergency_amb")
                    traci.vehicle.setColor(self.active_ambulance_id, (255, 0, 0, 255))
                    traci.vehicle.setSpeedMode(self.active_ambulance_id, 0)
                    traci.vehicle.setMaxSpeed(self.active_ambulance_id, 12.0)

                    traci.gui.trackVehicle("View #0", self.active_ambulance_id)
                    traci.gui.setZoom("View #0", 250)

            return f"Active (Live SUMO TraCI -> {hospital_info['name']})" if hospital_info else "Active"
        except Exception as e:
            print(f"[SUMO Override Error] {e}")
            return "Active (Hardware Sync)"

    def restore_normal_cycles(self, route_junctions):
        self.emergency_active = False
        if self.is_connected and SUMO_AVAILABLE:
            try:
                targets = self.active_tls_ids if self.active_tls_ids else route_junctions
                for tls_id in targets:
                    traci.trafficlight.setProgram(tls_id, "0")
                
                if self.active_ambulance_id in traci.vehicle.getIDList():
                    traci.vehicle.setColor(self.active_ambulance_id, (255, 255, 255, 255))
                    traci.vehicle.setSpeedMode(self.active_ambulance_id, 31)
                    traci.vehicle.setMaxSpeed(self.active_ambulance_id, 8.0)
            except Exception:
                pass

    def terminate_simulation(self):
        if self.is_connected and SUMO_AVAILABLE:
            try:
                traci.close()
            except Exception:
                pass
            self.is_connected = False

# ==========================================
# 2. DATABASE & CS-CBI MCDM ENGINE
# ==========================================
def init_db():
    conn = sqlite3.connect("smart_corridor.db")
    cursor = conn.cursor()
    cursor.execute("DROP TABLE IF EXISTS hospitals")
    cursor.execute("""
        CREATE TABLE hospitals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            specialty TEXT NOT NULL,
            distance_km REAL NOT NULL,
            est_traffic_delay_min INTEGER NOT NULL,
            icu_beds_available INTEGER NOT NULL,
            lat REAL NOT NULL,
            lon REAL NOT NULL
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS incident_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            emergency_type TEXT NOT NULL,
            assigned_hospital TEXT NOT NULL,
            eta_min REAL NOT NULL,
            time_saved_min REAL NOT NULL
        )
    """)
    
    mock_hospitals = [
        ("Satyanand Hospital, Kondhwa", "Cardiac", 2.1, 8, 0, 18.4735, 73.8895),
        ("Ruby Hall Clinic, Wanowrie", "Cardiac", 4.2, 12, 5, 18.4882, 73.8895),
        ("Bharati Hospital, Katraj", "Trauma", 3.6, 10, 7, 18.4575, 73.8565),
        ("Sahyadri Hospital, Bibwewadi", "Trauma", 3.2, 14, 3, 18.4765, 73.8645),
        ("Sahyadri Hospital, Bibwewadi", "Neurology", 3.2, 10, 6, 18.4765, 73.8645),
        ("Bharati Hospital, Katraj", "Neurology", 3.6, 12, 4, 18.4575, 73.8565),
        ("Motherhood Hospital, Lullanagar", "Pediatrics", 3.8, 9, 5, 18.4865, 73.8845),
        ("Satyanand Hospital, Kondhwa", "Orthopedic", 2.1, 6, 4, 18.4735, 73.8895),
        ("Ruby Hall Clinic, Wanowrie", "Orthopedic", 4.2, 11, 3, 18.4882, 73.8895)
    ]
    cursor.executemany("""
        INSERT INTO hospitals (name, specialty, distance_km, est_traffic_delay_min, icu_beds_available, lat, lon)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, mock_hospitals)
    conn.commit()
    conn.close()

def find_optimal_hospital(emergency_type, log_incident=True):
    conn = sqlite3.connect("smart_corridor.db")
    cursor = conn.cursor()
    cursor.execute("""
        SELECT id, name, distance_km, est_traffic_delay_min, icu_beds_available, lat, lon
        FROM hospitals 
        WHERE specialty = ? AND icu_beds_available > 0
    """, (emergency_type,))
    candidates = cursor.fetchall()
    
    if not candidates:
        conn.close()
        return None
    
    best_hospital = None
    lowest_cost = float('inf')
    
    for h_id, name, dist, traffic_delay, beds, lat, lon in candidates:
        base_travel_time = (dist / 45) * 60 
        total_transit_time = base_travel_time + traffic_delay
        cost_score = (total_transit_time * 0.7) - (beds * 0.3)
        
        if cost_score < lowest_cost:
            lowest_cost = cost_score
            corridor_eta = round(base_travel_time + (traffic_delay * 0.35), 1)
            time_saved = round(total_transit_time - corridor_eta, 1)
            best_hospital = {
                "name": name,
                "distance": dist,
                "traffic_delay": traffic_delay,
                "beds": beds,
                "normal_eta": round(total_transit_time, 1),
                "eta": corridor_eta,
                "time_saved": time_saved,
                "lat": lat,
                "lon": lon
            }

    if log_incident:
        cursor.execute("""
            INSERT INTO incident_logs (timestamp, emergency_type, assigned_hospital, eta_min, time_saved_min)
            VALUES (?, ?, ?, ?, ?)
        """, (datetime.now().strftime("%H:%M:%S"), emergency_type, best_hospital["name"], best_hospital["eta"], best_hospital["time_saved"]))
        conn.commit()

    conn.close()
    return best_hospital

def get_kpi_stats():
    conn = sqlite3.connect("smart_corridor.db")
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*), AVG(time_saved_min) FROM incident_logs")
    count, avg_saved = cursor.fetchone()
    conn.close()
    return count or 0, round(avg_saved or 0.0, 1)

# ==========================================
# 3. MULTI-AGENCY TKINTER DASHBOARD
# ==========================================
class SmartCorridorApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Smart Emergency Corridor - Command Console")
        self.root.geometry("920x640")
        self.root.configure(bg="#f4f6f9")
        
        self.sumo_engine = SumoTrafficController()
        self.sumo_engine.on_corridor_completed = self.reset_dashboard_idle
        self.sumo_engine.establish_v2i_connection()
        
        self.junctions = self.sumo_engine.active_tls_ids if self.sumo_engine.active_tls_ids else ["J1_Kondhwa", "J2_Lullanagar", "J3_Wanowrie"]
        
        self.serial_port = None
        self.running_serial_thread = False
        self.corridor_active = False

        header = tk.Frame(self.root, bg="#d9534f", height=55)
        header.pack(fill="x")
        tk.Label(header, text="SMART EMERGENCY CORRIDOR COMMAND CONSOLE", font=("Arial", 14, "bold"), fg="white", bg="#d9534f").pack(pady=14)
        
        main_frame = tk.Frame(self.root, bg="#f4f6f9")
        main_frame.pack(fill="both", expand=True, padx=15, pady=15)
        
        left_frame = tk.Frame(main_frame, bg="#f4f6f9")
        left_frame.pack(side="left", fill="y")

        input_frame = tk.LabelFrame(left_frame, text=" Dispatch & Hardware Link ", font=("Arial", 10, "bold"), bg="white", padx=12, pady=10)
        input_frame.pack(fill="x")
        
        tk.Label(input_frame, text="Emergency Specialty:", font=("Arial", 10), bg="white").pack(anchor="w", pady=(2, 4))
        self.emergency_var = tk.StringVar(value="Cardiac")
        ttk.Combobox(
            input_frame, 
            textvariable=self.emergency_var, 
            values=["Cardiac", "Trauma", "Neurology", "Pediatrics", "Orthopedic"], 
            state="readonly"
        ).pack(fill="x", pady=4)
        
        tk.Button(input_frame, text="Trigger Manual Preemption", font=("Arial", 10, "bold"), bg="#5cb85c", fg="white", relief="flat", command=self.manual_trigger).pack(fill="x", pady=(10, 6))
        tk.Button(input_frame, text="Reset Corridor (Clear)", font=("Arial", 9, "bold"), bg="#f0ad4e", fg="white", relief="flat", command=self.reset_dashboard_idle).pack(fill="x", pady=(0, 15))
        
        tk.Label(input_frame, text="Traffic Receiver COM Port:", font=("Arial", 10), bg="white").pack(anchor="w", pady=2)
        self.port_var = tk.StringVar()
        self.port_dropdown = ttk.Combobox(input_frame, textvariable=self.port_var, state="readonly")
        self.port_dropdown.pack(fill="x", pady=4)
        self.refresh_serial_ports()
        
        self.connect_btn = tk.Button(input_frame, text="Connect ESP32 Receiver", font=("Arial", 10, "bold"), bg="#0275d8", fg="white", relief="flat", command=self.toggle_serial_connection)
        self.connect_btn.pack(fill="x", pady=8)

        kpi_frame = tk.LabelFrame(left_frame, text=" CS-CBI System Analytics ", font=("Arial", 10, "bold"), bg="white", padx=12, pady=10)
        kpi_frame.pack(fill="x", pady=(15, 0))
        self.kpi_text = tk.Label(kpi_frame, text="Dispatches Logged: 0\nAvg Golden Hour Saved: 0.0 mins", font=("Arial", 10), fg="#333", bg="white", justify="left")
        self.kpi_text.pack(anchor="w")

        right_frame = tk.Frame(main_frame, bg="#f4f6f9")
        right_frame.pack(side="right", fill="both", expand=True, padx=(15, 0))
        
        self.driver_box = tk.LabelFrame(right_frame, text=" Ambulance Driver Navigation View ", font=("Arial", 10, "bold"), bg="white", padx=10, pady=8)
        self.driver_box.pack(fill="x", pady=(0, 10))
        self.driver_text = tk.Label(self.driver_box, text="System Idle. Ambulance patrolling in Standby Mode...", font=("Arial", 10, "italic"), fg="#777", bg="white", justify="left")
        self.driver_text.pack(anchor="w")
        
        self.hospital_box = tk.LabelFrame(right_frame, text=" Targeted Hospital Resource View ", font=("Arial", 10, "bold"), bg="white", padx=10, pady=8)
        self.hospital_box.pack(fill="x", pady=(0, 10))
        self.hospital_text = tk.Label(self.hospital_box, text="System Idle. No incoming patient tracking requests.", font=("Arial", 10, "italic"), fg="#777", bg="white", justify="left")
        self.hospital_text.pack(anchor="w")
        
        self.police_box = tk.LabelFrame(right_frame, text=" Traffic Police Control Node (LoRa + SUMO TraCI) ", font=("Arial", 10, "bold"), bg="white", padx=10, pady=8)
        self.police_box.pack(fill="x")
        self.police_text = tk.Label(self.police_box, text="System Idle. Signals operating on normal adaptive cycles.", font=("Arial", 10, "italic"), fg="#777", bg="white", justify="left")
        self.police_text.pack(anchor="w")
        
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.step_sumo()

    def step_sumo(self):
        if self.sumo_engine.is_connected:
            try:
                traci.simulationStep()
                self.sumo_engine.ensure_patrol_ambulance()
            except Exception as e:
                print(f"[SUMO Step Notice] {e}")
        self.root.after(200, self.step_sumo)

    def refresh_serial_ports(self):
        ports = [port.device for port in serial.tools.list_ports.comports()]
        self.port_dropdown['values'] = ports
        if ports:
            self.port_dropdown.current(0)

    def toggle_serial_connection(self):
        if not self.running_serial_thread:
            selected_port = self.port_var.get()
            if not selected_port:
                messagebox.showwarning("Port Missing", "Select a valid ESP32 COM port first.")
                return
            try:
                self.serial_port = serial.Serial()
                self.serial_port.port = selected_port
                self.serial_port.baudrate = 115200
                self.serial_port.timeout = 0.2
                self.serial_port.dtr = False
                self.serial_port.rts = False
                self.serial_port.open()
                
                self.running_serial_thread = True
                self.connect_btn.config(text="Disconnect ESP32", bg="#d9534f")
                print(f"[Serial] Connected to {selected_port}. Listening for LoRa packets...")
                threading.Thread(target=self.read_hardware_serial_stream, daemon=True).start()
            except Exception as e:
                messagebox.showerror("Serial Error", f"Could not open port: {e}")
        else:
            self.close_serial()

    def read_hardware_serial_stream(self):
        while self.running_serial_thread and self.serial_port and self.serial_port.is_open:
            try:
                raw_bytes = self.serial_port.readline()
                if raw_bytes:
                    raw_data = raw_bytes.decode('utf-8', errors='ignore').strip()
                    if raw_data:
                        print(f"[ESP32 -> Python] {raw_data}")
                    if "EMERGENCY_CORRIDOR_ACTIVE" in raw_data:
                        parts = raw_data.split(",")
                        lat = parts[1] if len(parts) >= 2 else "18.46360"
                        lng = parts[2] if len(parts) >= 3 else "73.86820"
                        self.root.after(0, self.process_emergency, lat, lng)
                    elif "CORRIDOR_CLEARED" in raw_data:
                        self.root.after(0, self.reset_dashboard_idle, False)
            except Exception as e:
                print(f"[Serial Error] {e}")
                break

    def manual_trigger(self):
        self.corridor_active = False
        self.process_emergency()

    def process_emergency(self, telemetry_lat=None, telemetry_lng=None):
        emergency_type = self.emergency_var.get()
        is_new_dispatch = not self.corridor_active
        self.corridor_active = True

        result = find_optimal_hospital(emergency_type, log_incident=is_new_dispatch)
        if not result:
            messagebox.showerror("CRITICAL", f"No ICU beds available for {emergency_type}!")
            return
            
        preemption_status = self.sumo_engine.trigger_dynamic_green_corridor(
            self.junctions, 
            hospital_info=result, 
            is_new_dispatch=is_new_dispatch
        )
        gps_line = f"\nLive LoRa GPS Telemetry: Lat {telemetry_lat}, Lng {telemetry_lng}" if telemetry_lat else "\nTelemetry Source: Manual Dispatch Override"
        
        self.driver_text.config(
            text=f"Target Route Locked: {result['name']}\n"
                 f"Distance: {result['distance']} km  |  Corridor ETA: {result['eta']} mins (Saved {result['time_saved']} mins){gps_line}",
            font=("Arial", 10, "bold"), fg="#0275d8"
        )
        self.hospital_text.config(
            text=f"INCOMING ALERT ({emergency_type.upper()} EMERGENCY)\n"
                 f"Status: ETA {result['eta']} mins. ICU Bed Reserved.\n"
                 f"Remaining ICU Capacity Post-Admit: {result['beds'] - 1} beds.",
            font=("Arial", 10, "bold"), fg="#f0ad4e"
        )
        self.police_text.config(
            text=f"DYNAMIC GREEN CORRIDOR INITIATED\n"
                 f"Status: {preemption_status}\n"
                 f"Preempted Junctions: {len(self.junctions)} City Signals -> Forced GREEN",
            font=("Arial", 10, "bold"), fg="#5cb85c"
        )

        total_cases, avg_saved = get_kpi_stats()
        self.kpi_text.config(text=f"Dispatches Logged: {total_cases}\nAvg Golden Hour Saved: {avg_saved} mins", font=("Arial", 10, "bold"))

    def reset_dashboard_idle(self, keep_lock=False):
        if not keep_lock:
            self.corridor_active = False
        self.sumo_engine.restore_normal_cycles(self.junctions)
        self.driver_text.config(text="Corridor Cleared. Ambulance returned to Standby Patrol Mode.", font=("Arial", 10, "italic"), fg="#777")
        self.police_text.config(text="Corridor Cleared. Signals restored to normal adaptive cycles.", font=("Arial", 10, "italic"), fg="#777")

    def close_serial(self):
        self.running_serial_thread = False
        if self.serial_port and self.serial_port.is_open:
            self.serial_port.close()
        self.connect_btn.config(text="Connect ESP32 Receiver", bg="#0275d8")

    def on_close(self):
        self.close_serial()
        self.sumo_engine.terminate_simulation()
        self.root.destroy()

if __name__ == "__main__":
    init_db()
    root = tk.Tk()
    app = SmartCorridorApp(root)
    root.mainloop()
