import { TopBar, Ticker } from './modules/TopBar'
import { WalletPnL, PayoffBowtie } from './modules/WalletPnL'
import { EdgeOscillator } from './modules/EdgeOscillator'
import { AskCurve } from './modules/AskCurve'
import { FillArrival } from './modules/FillArrival'
import { LiveTrades } from './modules/LiveTrades'
import { InventoryHedge } from './modules/InventoryHedge'
import { KalmanPanel } from './modules/KalmanPanel'
import { DecisionTrace, PhasePortrait } from './modules/DecisionTrace'
import { NeuralRow } from './modules/NeuralSphere'

export default function App() {
  return (
    <div className="flex min-h-full flex-col">
      <TopBar />
      <Ticker />
      <main className="grid flex-1 grid-cols-12 gap-1.5 p-1.5">
        {/* linha 1: carteira | edge + ask curve | fill arrival */}
        <div className="col-span-12 grid h-[440px] grid-rows-[1.15fr_1fr] gap-1.5 lg:col-span-3">
          <WalletPnL />
          <PayoffBowtie />
        </div>
        <div className="col-span-12 grid h-[440px] grid-rows-[1.25fr_1fr] gap-1.5 lg:col-span-6">
          <EdgeOscillator />
          <AskCurve />
        </div>
        <div className="col-span-12 h-[440px] lg:col-span-3">
          <FillArrival />
        </div>

        {/* linha 2: Neural Sphere (grande) ligada à Score Ladder */}
        <NeuralRow />

        {/* linha 3: live trades | inventory & hedge */}
        <div className="col-span-12 h-[300px] lg:col-span-7">
          <LiveTrades />
        </div>
        <div className="col-span-12 h-[300px] lg:col-span-5">
          <InventoryHedge />
        </div>

        {/* linha 4: kalman | decision trace | phase portrait */}
        <div className="col-span-12 h-[330px] lg:col-span-6">
          <KalmanPanel />
        </div>
        <div className="col-span-12 h-[330px] lg:col-span-3">
          <DecisionTrace />
        </div>
        <div className="col-span-12 h-[330px] lg:col-span-3">
          <PhasePortrait />
        </div>
      </main>
      <footer className="flex h-6 items-center gap-6 overflow-hidden border-t border-line px-3 text-[10px] uppercase tracking-[0.1em] text-dim">
        <span>paper trading · nenhuma ordem real é enviada com DRY_RUN=true</span>
        <span>edge ≥ 2× custo round-trip</span>
        <span>kill switch: perda diária 3%</span>
        <span>slippage máx 10bps</span>
      </footer>
    </div>
  )
}
