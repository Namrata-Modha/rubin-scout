/**
 * The object page shows a TNS status for TNS objects, whose stored confidence
 * is a placeholder, and copes with a SIMBAD match that has no type.
 */

import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import AlertDetail from '../pages/AlertDetail';
import { getAlertDetail } from '../lib/api';

vi.mock('../lib/api', async (importActual) => ({ ...(await importActual()), getAlertDetail: vi.fn() }));
vi.mock('../components/LightCurveChart', () => ({ default: () => null }));
vi.mock('../components/VisibilityCard', () => ({ default: () => null }));
vi.mock('../components/CosmicAnimation', () => ({ default: () => null }));

const object = {
  oid: 'AT2026frd', ra: 10, dec: 20, n_detections: 1, broker_source: 'tns',
  classification: 'SNIa', sub_classification: 'SN Ia-pec', classification_probability: 1,
  tns_classified: true,
};

const show = async (fields) => {
  getAlertDetail.mockResolvedValue({
    object: { ...object, ...fields }, light_curve: [], probabilities: [],
  });
  render(
    <MemoryRouter initialEntries={['/alert/AT2026frd']}>
      <Routes><Route path="/alert/:oid" element={<AlertDetail />} /></Routes>
    </MemoryRouter>
  );
  await screen.findByText('Observations');
};

describe('Object page', () => {
  it('says a TNS object is classified, with its TNS type and no percentage', async () => {
    await show({});
    expect(screen.getByText('Classified')).toBeInTheDocument();
    expect(screen.getByText('SN Ia-pec')).toBeInTheDocument();
    expect(screen.queryByText(/%|confidence/i)).not.toBeInTheDocument();
  });

  it('says a TNS object without a type is not yet classified', async () => {
    await show({
      classification: null, sub_classification: null, classification_probability: 0.5,
      tns_classified: false,
    });
    expect(screen.getByText('Not yet classified')).toBeInTheDocument();
    expect(screen.queryByText(/%|confidence/i)).not.toBeInTheDocument();
  });

  it('keeps the classifier score of an ALeRCE object', async () => {
    await show({ broker_source: 'alerce', classification_probability: 0.72, tns_classified: null });
    expect(screen.getByText('72%')).toBeInTheDocument();
    expect(screen.queryByText('TNS status')).not.toBeInTheDocument();
  });

  it.each([
    ['Red Supergiant', /classified in SIMBAD as Red Supergiant \(s\*r\)$/],
    [null, /classified in SIMBAD as s\*r$/],
  ])('shows the SIMBAD type code with its description %s', async (description, text) => {
    await show({
      cross_match_name: 'Betelgeuse', cross_match_type: 's*r',
      cross_match_type_description: description,
    });
    expect(screen.getByText(/This object is near/)).toHaveTextContent(text);
  });

  it('names a SIMBAD match that has no type', async () => {
    await show({ cross_match_name: 'M31', cross_match_type: null });
    expect(screen.getByText('M31')).toBeInTheDocument();
    expect(screen.queryByText(/in SIMBAD/)).not.toBeInTheDocument();
  });
});
