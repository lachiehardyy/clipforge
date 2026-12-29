import {Composition, registerRoot} from 'remotion';
import {Captions} from './Captions.jsx';

const Root = () => (
  <Composition
    id="Captions"
    component={Captions}
    width={1080}
    height={400}
    fps={30}
    durationInFrames={1}
    defaultProps={{width: 1080, height: 400, times: [0], lines: [], look: {}}}
    calculateMetadata={({props}) => ({width: props.width, height: props.height, durationInFrames: props.times.length})}
  />
);

registerRoot(Root);
