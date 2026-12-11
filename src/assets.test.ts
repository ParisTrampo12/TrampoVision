import { afterEach, describe, expect, it, vi } from 'vitest';

afterEach(() => {
  vi.unstubAllEnvs();
  vi.resetModules();
});

describe('model addresses', () => {
  it('reads the HumanArt detector from its own address when the build has one', async () => {
    vi.stubEnv('VITE_HUMANART_DETECTOR_URL', ' https://club.example/assets/trampovision/models/yolox_s_humanart.onnx ');
    const { modelOverride } = await import('./assets');
    expect(modelOverride('yolox_s_humanart.onnx')).toBe(
      'https://club.example/assets/trampovision/models/yolox_s_humanart.onnx',
    );
    expect(modelOverride('rtmpose_m_halpe26.onnx')).toBeNull();
  });

  it('leaves every model in the asset folder without it', async () => {
    vi.stubEnv('VITE_HUMANART_DETECTOR_URL', '');
    const { modelOverride } = await import('./assets');
    expect(modelOverride('yolox_s_humanart.onnx')).toBeNull();
  });
});
