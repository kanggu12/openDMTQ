/*
 * The pictures of a broadcast or a recording in the order they are decoded.
 *
 * Every picture in a stream says when it is shown. One that is made from a later picture comes after that one in the
 * stream, and then each needs a second time as well: when it is decoded. The PC client up to 0.13.0 sent every other
 * picture that way and no second time; hls.js takes the first for it, hands the browser the pictures in the order they are
 * shown, and every other one comes out broken as soon as something moves. The second time is put in here, before hls.js
 * sees the piece: for a broadcast of such a client, and for every recording made with one. A stream that has both times,
 * or needs only one (a phone's, a newer client's), is left as it is.
 */
(function () {
  'use strict';
  const PACKET = 188;

  // A time of 33 bits as a stream writes it, five bytes with marks between them, at `at`; and one written.
  const time = (b, at) => (b[at] >> 1 & 7) * 0x40000000 + (b[at + 1] << 22 | (b[at + 2] >> 1) << 15 | b[at + 3] << 7 | b[at + 4] >> 1);
  function putTime(b, at, mark, t) {
    b[at] = mark << 4 | Math.floor(t / 0x40000000) << 1 | 1;
    b[at + 1] = t >>> 22;
    b[at + 2] = t >>> 14 | 1;
    b[at + 3] = t >>> 7;
    b[at + 4] = t << 1 | 1;
  }

  // One piece of a stream with its decode times, or the same one where nothing is missing.
  function ordered(data) {
    if (!data.length || data.length % PACKET || data[0] !== 0x47) return data;
    // Every picture: its packets, and the bytes of each that are its own.
    const pictures = [];
    let open = null, pid = -1;
    for (let p = 0; p < data.length; p += PACKET) {
      if (data[p] !== 0x47) return data;
      const at = p + 4 + (data[p + 3] & 0x20 ? 1 + data[p + 4] : 0), id = (data[p + 1] & 0x1f) << 8 | data[p + 2];
      if (data[p + 1] & 0x40 && (pid < 0 || id === pid)
          && data[at] === 0 && data[at + 1] === 0 && data[at + 2] === 1 && (data[at + 3] & 0xf0) === 0xe0) {
        // One with both times, or with more in its header than ours have: this stream needs nothing.
        if (data[at + 7] !== 0x80 || data[at + 8] < 5) return data;
        pid = id;
        open = { pts: time(data, at + 9), head: 9 + data[at + 8], from: [p], at: [at] };
        pictures.push(open);
      } else if (id === pid && open) {
        open.from.push(p);
        open.at.push(at);
      }
    }
    const shown = pictures.map(x => x.pts).sort((a, b) => a - b);
    // How many places the order of showing is ahead of the order of decoding: none, and the one time is enough.
    let ahead = 0;
    while (ahead < 5 && pictures.some((x, i) => i >= ahead && shown[i - ahead] > x.pts)) ahead++;
    if (!ahead || ahead > 4 || shown.length <= ahead) return data;

    // A longer header for each picture: its packets anew, where they were, and all others as they are.
    const first = new Map(pictures.map((x, i) => [x.from[0], i])), own = new Set(pictures.flatMap(x => x.from));
    const out = new Uint8Array(data.length + pictures.length * PACKET);
    let to = 0, counter = data[pictures[0].from[0] + 3] & 15;
    for (let p = 0; p < data.length; p += PACKET) {
      const i = first.get(p);
      if (i === undefined) {
        if (!own.has(p)) { out.set(data.subarray(p, p + PACKET), to); to += PACKET; }
        continue;
      }
      const x = pictures[i], at = x.at[0];
      const size = x.from.reduce((n, q, k) => n + q + PACKET - x.at[k], 0) - x.head + 19, body = new Uint8Array(size);
      // The header as it was, marked as having both times, and the times; a decode time before the piece's first picture
      // goes back from it by as much as the pictures are apart.
      body.set(data.subarray(at, at + 9));
      body[7] |= 0xc0;
      body[8] = 10;
      putTime(body, 9, 3, x.pts);
      putTime(body, 14, 1, Math.max(0, i < ahead ? shown[0] - (ahead - i) * (shown[1] - shown[0]) : shown[i - ahead]));
      let n = 19;
      x.from.forEach((q, k) => {
        const part = data.subarray(x.at[k] + (k ? 0 : x.head), q + PACKET);
        body.set(part, n);
        n += part.length;
      });
      // The first packet's own field (the stream's clock, the mark of a key frame) without its filling.
      const clock = data[p + 3] & 0x20 && data[p + 4] && data[p + 5] & 0x10 ? data.subarray(p + 5, p + 12) : null;
      for (let sent = 0; sent < size;) {
        const room = PACKET - 4, has = sent || !clock ? 0 : 8, left = size - sent;
        const field = left + has < room ? room - left : has;
        out[to] = 0x47;
        out[to + 1] = (sent ? 0 : 0x40) | pid >> 8;
        out[to + 2] = pid & 255;
        out[to + 3] = (field ? 0x30 : 0x10) | counter;
        counter = counter + 1 & 15;
        if (field) {
          out[to + 4] = field - 1;
          if (field > 1) {
            out.fill(255, to + 5, to + 4 + field);
            out[to + 5] = 0;
            if (has) {
              out.set(clock, to + 5);
              // Of what the field said it had, only what went along.
              out[to + 5] &= 0xf0;
            }
          }
        }
        const part = body.subarray(sent, sent + room - field);
        out.set(part, to + 4 + field);
        sent += part.length;
        to += PACKET;
      }
    }
    return out.subarray(0, to);
  }

  if (typeof module !== 'undefined') module.exports = { ordered };
  if (typeof window === 'undefined' || !window.Hls) return;
  // How many pieces were mended, for a look at it.
  window.liveOrder = { ordered, mended: 0 };
  // Every player made from here on fetches its pieces as hls.js does, and has them through ordered() on their way.
  Hls.DefaultConfig.fLoader = class extends Hls.DefaultConfig.loader {
    load(context, config, callbacks) {
      super.load(context, config, { ...callbacks, onSuccess: (response, stats, ...rest) => {
        if (response.data instanceof ArrayBuffer) {
          const was = new Uint8Array(response.data), now = ordered(was);
          if (now !== was) {
            response.data = now.slice().buffer;
            window.liveOrder.mended++;
          }
        }
        callbacks.onSuccess(response, stats, ...rest);
      } });
    }
  };
})();
