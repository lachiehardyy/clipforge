// One line of captions at a time, on a transparent strip. captionfx.py decides the lines, their times and the look;
// this only moves them. Picture n shows the moment times[n]: pictures where nothing moves are drawn once, not 30 times
// a second, so "frame" is never used as a clock here.
import {useEffect, useLayoutEffect, useRef, useState} from 'react';
import {AbsoluteFill, continueRender, delayRender, spring, useCurrentFrame} from 'remotion';
import anton from '../../fonts/Anton-Regular.ttf';
import poppins from '../../fonts/Poppins-ExtraBold.ttf';

const FONTS = {Anton: anton, 'Poppins ExtraBold': poppins};
const FPS = 30;

// 0 -> 1 with a little overshoot, t seconds after it began
const bounce = (t, look) =>
  t <= 0 ? 0 : spring({frame: t * FPS, fps: FPS, config: {damping: look.damping, stiffness: look.stiffness, mass: 0.6}});
const ease = (t, d) => {
  const x = Math.min(Math.max(t / d, 0), 1);
  return 1 - (1 - x) * (1 - x);
};

// A black outline with round corners: the word's shadow, moved all the way round it. (A text stroke has sharp corners.)
const outline = (r, drop) => {
  const ring = [];
  for (const d of [r, r / 2]) {
    for (let i = 0; i < 24; i++) {
      const a = (i * Math.PI) / 12;
      ring.push(`${(Math.cos(a) * d).toFixed(2)}px ${(Math.sin(a) * d).toFixed(2)}px 0 #000`);
    }
  }
  return [...ring, `0 ${drop + r / 2}px ${drop * 2}px rgba(0,0,0,.6)`].join(', ');
};

const useFont = (family) => {
  const [handle] = useState(() => delayRender('Loading the caption font'));
  useEffect(() => {
    const src = FONTS[family];
    const done = () => continueRender(handle);
    if (!src) {
      done();
      return;
    }
    const face = new FontFace(family, `url(${src})`);
    face.load().then((f) => {
      document.fonts.add(f);
      done();
    }, done);
  }, [family, handle]);
};

const Word = ({word, t, look, active}) => {
  const since = t - word.s;
  const shown = look.reveal === 'word' ? since >= 0 : true;
  let scale = 1;
  let y = 0;
  let rotate = 0;
  let opacity = shown ? 1 : 0;
  if (look.reveal === 'word') {
    const p = bounce(since, look);
    scale = look.from + (1 - look.from) * p;
    opacity = shown ? ease(since + 1 / FPS, 0.07) : 0;
    rotate = (word.tilt || 0) * p;
  } else if (active && look.activePop) {
    // the word being said jumps up a little and settles
    const p = bounce(since, look);
    scale = 1 + look.activePop * p * (1 - 0.45 * ease(since - 0.1, 0.18));
    y = -look.lift * p * (1 - ease(since - 0.1, 0.18));
  }
  const color = active && look.hi ? look.hi : word.color || '#FFFFFF';
  return (
    <span
      style={{
        display: 'inline-block',
        fontSize: `${word.size || 1}em`,
        color,
        opacity,
        transform: `translateY(${y}em) rotate(${rotate}deg) scale(${scale})`,
        transformOrigin: '50% 60%',
      }}
    >
      {word.t}
    </span>
  );
};

export const Captions = ({width, height, times, lines, look}) => {
  useFont(look.font);
  const t = times[useCurrentFrame()] ?? 0;
  const line = lines.find((l) => t >= l.s && t < l.e);
  const box = useRef(null);
  const [fit, setFit] = useState(1);
  const key = line ? line.s : -1;
  const [handle] = useState(() => delayRender('Fitting the line'));
  useLayoutEffect(() => {
    let live = true;
    const measure = async () => {
      try {
        if (FONTS[look.font]) {
          await document.fonts.load(`${look.size}px "${look.font}"`, 'A');
          await document.fonts.ready;
        }
      } catch {
        // the fallback font is measured instead
      }
      if (!live) return;
      const w = box.current ? box.current.offsetWidth : 0;      // not changed by the scale below
      setFit(w > width * 0.88 ? (width * 0.88) / w : 1);
      requestAnimationFrame(() => continueRender(handle));
    };
    measure();
    return () => {
      live = false;
    };
  }, [key, handle, look.font, look.size, width]);

  if (!line) return <AbsoluteFill />;
  let current = -1;
  line.words.forEach((w, i) => {
    if (t >= w.s - 0.001) current = i;
  });
  const inn = look.reveal === 'line' ? ease(t - line.s + 1 / FPS, 0.13) : 1;
  return (
    <AbsoluteFill style={{alignItems: 'center', justifyContent: 'center'}}>
      <div style={{transform: `scale(${fit}) translateY(${(1 - inn) * 0.18}em)`, opacity: inn, fontSize: look.size}}>
        <div
          ref={box}
          style={{
            display: 'flex',
            alignItems: 'baseline',
            gap: `${look.gap}em`,
            whiteSpace: 'nowrap',
            fontFamily: `"${look.font}", Arial, sans-serif`,
            fontWeight: look.weight,
            letterSpacing: `${look.spacing}em`,
            lineHeight: 1.2,
            textShadow: outline(look.stroke / 2, look.shadow),
          }}
        >
          {line.words.map((w, i) => (
            <Word key={i} word={w} t={t} look={look} active={i === current} />
          ))}
        </div>
      </div>
    </AbsoluteFill>
  );
};
