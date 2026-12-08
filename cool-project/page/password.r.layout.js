import hmUI from '@zos/ui'
import { px } from '@zos/utils'
import { DEVICE_WIDTH as W, DEVICE_HEIGHT as H } from '../utils/constants'

const DOT = px(14)
const GAP = px(18)

export const BACKGROUND = { x: 0, y: 0, w: W, h: H, color: 0x05080b }

export const TITLE = {
  x: px(24),
  y: Math.floor(H * 0.08),
  w: W - px(48),
  h: px(34),
  text_size: px(27),
  color: 0xdbe6ea,
  align_h: hmUI.align.CENTER_H,
}

export function dotStyle(index) {
  const total = DOT * 4 + GAP * 3
  return {
    x: Math.floor((W - total) / 2) + index * (DOT + GAP),
    y: Math.floor(H * 0.18),
    w: DOT,
    h: DOT,
    radius: DOT / 2,
    color: 0x26323a,
  }
}

export const DOT_OFF = 0x26323a
export const DOT_ON = 0x43b5a4

export const COUNTER = {
  x: px(28),
  y: Math.floor(H * 0.215),
  w: W - px(56),
  h: px(24),
  text_size: px(16),
  color: 0x43b5a4,
  align_h: hmUI.align.CENTER_H,
}

export const MESSAGE = {
  x: px(28),
  y: Math.floor(H * 0.265),
  w: W - px(56),
  h: px(26),
  text_size: px(16),
  color: 0xff7777,
  align_h: hmUI.align.CENTER_H,
}

export const KEYS = ['1', '2', '3', '4', '5', '6', '7', '8', '9', '⌫', '0', 'OK']

export function keyStyle(index) {
  const label = KEYS[index]
  const btn = Math.floor(Math.min(W, H) * 0.125)
  const gap = Math.floor(btn * 0.14)
  const gridW = btn * 3 + gap * 2
  const x0 = Math.floor((W - gridW) / 2)
  const y0 = Math.floor(H * 0.33)
  const isOk = label === 'OK'
  const isDelete = label === '⌫'
  return {
    x: x0 + (index % 3) * (btn + gap),
    y: y0 + Math.floor(index / 3) * (btn + gap),
    w: btn,
    h: btn,
    radius: Math.floor(btn / 2),
    text: label,
    text_size: isOk ? px(18) : px(26),
    color: 0xffffff,
    normal_color: isOk ? 0x216b62 : isDelete ? 0x392526 : 0x172128,
    press_color: isOk ? 0x2a8c7e : 0x344650,
  }
}
