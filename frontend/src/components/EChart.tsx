import { useEffect, useRef } from 'react'
import * as echarts from 'echarts/core'
import { BarChart, CustomChart, HeatmapChart, LineChart, ScatterChart } from 'echarts/charts'
import { TitleComponent, GridComponent, MarkAreaComponent, MarkLineComponent, MarkPointComponent, VisualMapComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'

echarts.use([TitleComponent, LineChart, BarChart, HeatmapChart, ScatterChart, CustomChart, GridComponent, MarkLineComponent, MarkAreaComponent, MarkPointComponent, VisualMapComponent, TooltipComponent, CanvasRenderer])

export type EOption = echarts.EChartsCoreOption

/** ECharts em canvas; setOption com lazyUpdate, sem animação (atualização em tempo real). */
export function EChart({ option, className = '' }: { option: EOption; className?: string }) {
  const el = useRef<HTMLDivElement>(null)
  const chart = useRef<echarts.ECharts | null>(null)
  useEffect(() => {
    if (!el.current) return
    const c = echarts.init(el.current, undefined, { renderer: 'canvas' })
    chart.current = c
    const ro = new ResizeObserver(() => c.resize())
    ro.observe(el.current)
    return () => { ro.disconnect(); c.dispose(); chart.current = null }
  }, [])
  useEffect(() => {
    chart.current?.setOption({ animation: false, ...option }, { lazyUpdate: true })
  }, [option])
  return <div ref={el} className={`absolute inset-0 ${className}`} />
}

export const axisCommon = {
  axisLine: { lineStyle: { color: '#1E2633' } },
  axisTick: { show: false },
  axisLabel: { color: '#5B6678', fontSize: 9, fontFamily: 'ui-monospace, Menlo, monospace' },
  splitLine: { lineStyle: { color: '#151B26' } },
}
