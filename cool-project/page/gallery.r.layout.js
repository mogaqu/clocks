import hmUI from '@zos/ui'
import { px } from '@zos/utils'
import { DEVICE_WIDTH as W, DEVICE_HEIGHT as H } from '../utils/constants'

const TAB_ON = { normal_color: 0x216b62, press_color: 0x2a8c7e }
const TAB_OFF = { normal_color: 0x172128, press_color: 0x344650 }
export { TAB_ON, TAB_OFF }

export const BACKGROUND = { x: 0, y: 0, w: W, h: H, color: 0x05080b }

export const TITLE = {
  x: px(20),
  y: px(18),
  w: W - px(40),
  h: px(34),
  text_size: px(26),
  color: 0xe1ebef,
  align_h: hmUI.align.CENTER_H,
}

export const TAB_LOCAL = {
  x: px(36),
  y: px(62),
  w: Math.floor(W / 2) - px(44),
  h: px(44),
  radius: px(22),
  text_size: px(17),
  color: 0xffffff,
  ...TAB_ON,
}

export const TAB_REMOTE = {
  x: Math.floor(W / 2) + px(8),
  y: px(62),
  w: Math.floor(W / 2) - px(44),
  h: px(44),
  radius: px(22),
  text_size: px(17),
  color: 0xffffff,
  ...TAB_OFF,
}

export const STATUS = {
  x: px(24),
  y: px(114),
  w: W - px(48),
  h: px(28),
  text_size: px(16),
  color: 0x83939a,
  align_h: hmUI.align.CENTER_H,
}

export const COUNTER = {
  x: px(24),
  y: H - px(40),
  w: W - px(48),
  h: px(20),
  text_size: px(14),
  color: 0x54656e,
  align_h: hmUI.align.CENTER_H,
}

export function rowStyle(i) {
  return {
    x: px(36),
    y: px(151) + i * px(48),
    w: W - px(72),
    h: px(43),
    radius: px(12),
    text_size: px(17),
    color: 0xe6eef1,
    normal_color: 0x142027,
    press_color: 0x28434a,
  }
}

export const PREV_BTN = {
  x: px(72),
  y: H - px(76),
  w: px(116),
  h: px(36),
  radius: px(18),
  text_size: px(15),
  color: 0xffffff,
  ...TAB_OFF,
}

export const NEXT_BTN = {
  x: W - px(188),
  y: H - px(76),
  w: px(116),
  h: px(36),
  radius: px(18),
  text_size: px(15),
  color: 0xffffff,
  ...TAB_OFF,
}
