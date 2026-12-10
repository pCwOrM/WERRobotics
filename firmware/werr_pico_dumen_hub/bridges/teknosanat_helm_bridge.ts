/**
 * teknosanat_helm_bridge.ts
 * ============================================================================
 * Optional WebSocket Hardware Bridge connecting `PrensesMTN/pico-dumen-hub`
 * (ws://192.168.4.1:8080) directly into `PrensesMTN/teknosanat-ship`
 * (`src/core/Engine.ts`).
 *
 * Drop this file into `teknosanat-ship/src/services/helmBridge.ts` and attach
 * it to your `Engine` instance so exhibition visitors can rotate the 3D ship
 * hull in exterior mode or steer first-person walkthrough yaw with the
 * physical Pico WH maritime helm.
 * ============================================================================
 */

export interface HelmTelemetry {
  angle: number;
  speed: number;
  throttle?: number;
  rev?: boolean;
  ok?: boolean;
  throttle_ok?: boolean;
  werr_energy?: number;
}

export interface TeknosanatEngineLike {
  viewMode: 'exterior' | 'walkthrough' | 'scan';
  shipGroup: { rotation: { y: number } };
  controls?: { update: () => void };
}

export interface HelmBridgeOptions {
  wsUrl?: string;
  reconnectMs?: number;
  invert?: boolean;
  onTelemetry?: (data: HelmTelemetry) => void;
  onStatusChange?: (connected: boolean) => void;
}

export class TeknosanatHelmBridge {
  private ws: WebSocket | null = null;
  private reconnectTimer: number | null = null;
  private zeroOffset = 0;
  private lastRawAngle = 0;
  private disposed = false;
  private readonly wsUrl: string;
  private readonly reconnectMs: number;
  private readonly invert: boolean;
  private readonly engine: TeknosanatEngineLike;
  private readonly onTelemetry?: (data: HelmTelemetry) => void;
  private readonly onStatusChange?: (connected: boolean) => void;

  constructor(engine: TeknosanatEngineLike, opts: HelmBridgeOptions = {}) {
    this.engine = engine;
    this.wsUrl = opts.wsUrl ?? 'ws://192.168.4.1:8080';
    this.reconnectMs = opts.reconnectMs ?? 2000;
    this.invert = opts.invert ?? false;
    this.onTelemetry = opts.onTelemetry;
    this.onStatusChange = opts.onStatusChange;
  }

  public connect(): void {
    if (this.disposed) return;
    try {
      this.ws = new WebSocket(this.wsUrl);
      this.ws.onopen = () => this.onStatusChange?.(true);
      this.ws.onmessage = (ev: MessageEvent) => {
        try {
          const data = JSON.parse(String(ev.data)) as HelmTelemetry;
          this.lastRawAngle = Number(data.angle) || 0;
          const relDeg = (this.lastRawAngle - this.zeroOffset) * (this.invert ? -1 : 1);
          this.applyToEngine(relDeg);
          this.onTelemetry?.(data);
        } catch {
          // Ignore malformed frame
        }
      };
      this.ws.onclose = () => {
        this.onStatusChange?.(false);
        if (!this.disposed) {
          this.reconnectTimer = window.setTimeout(() => this.connect(), this.reconnectMs);
        }
      };
      this.ws.onerror = () => {
        this.ws?.close();
      };
    } catch {
      this.onStatusChange?.(false);
    }
  }

  public recenter(): void {
    this.zeroOffset = this.lastRawAngle;
  }

  private applyToEngine(relDeg: number): void {
    const rad = (relDeg * Math.PI) / 180;
    if (this.engine.viewMode === 'exterior') {
      // Smoothly map physical helm rotation to 3D mothership hull yaw
      this.engine.shipGroup.rotation.y = rad * 0.5;
      this.engine.controls?.update();
    }
  }

  public dispose(): void {
    this.disposed = true;
    if (this.reconnectTimer !== null) {
      window.clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    this.ws?.close();
    this.ws = null;
  }
}
