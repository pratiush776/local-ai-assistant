// Collapse short render quanta to ~16 ms messages. An explicit flush answers
// only after every pending sample, including a partial batch, has been posted.
class Tap extends AudioWorkletProcessor {
  constructor() {
    super()
    this.buffer = new Float32Array(Math.ceil(sampleRate * 0.016))
    this.used = 0
    this.port.onmessage = ({ data }) => {
      if (data !== 'flush') return
      this.emit()
      this.port.postMessage('flushed')
    }
  }

  emit() {
    if (!this.used) return
    const samples = this.buffer.slice(0, this.used)
    this.port.postMessage(samples, [samples.buffer])
    this.used = 0
  }

  process(inputs) {
    const channel = inputs[0]?.[0]
    if (!channel) return true
    for (let i = 0; i < channel.length; i++) {
      this.buffer[this.used++] = channel[i]
      if (this.used === this.buffer.length) this.emit()
    }
    return true
  }
}

registerProcessor('splash-tap', Tap)
