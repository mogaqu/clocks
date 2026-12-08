import hmUI from '@zos/ui'
import { px } from '@zos/utils'
import { DEVICE_WIDTH as W, DEVICE_HEIGHT as H } from '../utils/constants'

export const BACKGROUND = { x: 0, y: 0, w: W, h: H, color: 0x05080b }

export const TITLE = {
  x: px(20),
  y: Math.floor(H * 0.23),
  w: W - px(40),
  h: px(58),
  text_size: px(42),
  color: 0xe7f0f5,
  align_h: hmUI.align.CENTER_H,
  align_v: hmUI.align.CENTER_V,
}

export const SUBTITLE = {
  x: px(42),
  y: Math.floor(H * 0.39),
  w: W - px(84),
  h: px(56),
  text_size: px(21),
  color: 0x7f929d,
  align_h: hmUI.align.CENTER_H,
  align_v: hmUI.align.CENTER_V,
}

export const WATCH_BTN = {
  x: px(68),
  y: Math.floor(H * 0.53),
  w: W - px(136),
  h: px(60),
  radius: px(30),
  text_size: px(22),
  color: 0xffffff,
  normal_color: 0x216b62,
  press_color: 0x2a8c7e,
}

export const DOWNLOAD_BTN = {
  x: px(68),
  y: Math.floor(H * 0.53) + px(72),
  w: W - px(136),
  h: px(60),
  radius: px(30),
  text_size: px(22),
  color: 0xffffff,
  normal_color: 0x172128,
  press_color: 0x344650,
}

// обратная совместимость со старым именем
export const OPEN_BTN = WATCH_BTN

export const HINT = {
  x: px(35),
  y: Math.floor(H * 0.85),
  w: W - px(70),
  h: px(28),
  text_size: px(15),
  color: 0x54656e,
  align_h: hmUI.align.CENTER_H,
}
