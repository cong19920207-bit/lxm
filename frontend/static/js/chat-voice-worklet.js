/* 单声道、16 kHz。录满或正常松手时，末包与结束确认共用一条有序端口。 */
class ChatVoiceProcessor extends AudioWorkletProcessor {
  constructor() {
    super()
    this.packet = new Int16Array(640)
    this.phase = this.sum = this.count = this.offset = this.samples = 0
    this.closed = false
    this.port.onmessage = ({data}) => {
      if (data === 'finish') this.finish()
      else if (data === 'cancel') {
        this.closed = true
        this.packet.fill(0)
        this.sum = this.offset = 0
      }
    }
  }
  emit() {
    if (!this.offset) return
    const raw = this.packet.slice(0, this.offset).buffer
    this.port.postMessage(raw, [raw])
    this.offset = 0
  }
  finish() {
    if (this.closed) return
    this.closed = true
    this.emit()
    this.port.postMessage({type:'finished', samples:this.samples})
  }
  process(inputs) {
    if (this.closed) return false
    const channel = inputs[0]?.[0]
    if (!channel) return true
    for (const value of channel) {
      this.phase += 16000
      this.sum += value
      this.count++
      if (this.phase < sampleRate) continue
      this.phase -= sampleRate
      this.packet[this.offset++] = Math.round(Math.max(-1, Math.min(1, this.sum / this.count)) * 32767)
      this.count = this.sum = 0
      if (++this.samples === 1) this.port.postMessage({type:'started'})
      if (this.offset === this.packet.length) this.emit()
      if (this.samples === 60 * 16000) {
        this.finish()
        return false
      }
    }
    return true
  }
}
registerProcessor('chat-voice-input', ChatVoiceProcessor)
