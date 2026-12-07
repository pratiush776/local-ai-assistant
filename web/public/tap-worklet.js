// The microphone's samples, as they come, handed to the page at the audio context's own
// rate: the page encodes them, the backend resamples. Its outputs stay silent.
class Tap extends AudioWorkletProcessor {
  process(inputs) {
    const channel = inputs[0]?.[0]
    if (channel) this.port.postMessage(channel.slice(0))
    return true
  }
}

registerProcessor('splash-tap', Tap)
