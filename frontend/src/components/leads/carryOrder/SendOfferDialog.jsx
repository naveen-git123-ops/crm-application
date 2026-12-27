import React, { useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import { toast } from 'sonner';
import { Eye, Loader2, Plus, Send, Trash2 } from 'lucide-react';

import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { getApiErrorMessage } from '@/lib/apiErrors';
import { cn } from '@/lib/utils';

const emptyMotorLine = () => ({ description: '', qty: 1, uom: 'NOS', unit_price: 0 });
const emptyChemProduct = () => ({
  product: '',
  ppm: '',
  freq: 'Daily',
  function: '',
  qty_per_dose: '',
  pack_size: '',
  price_per_kg: 0,
  cost_per_day: 0,
  cost_per_month: 0,
});

function Field({ id, label, children, className }) {
  return (
    <div className={cn('space-y-1', className)}>
      <Label htmlFor={id} className="text-xs font-semibold text-foreground">{label}</Label>
      {children}
    </div>
  );
}

export function SendOfferDialog({
  open,
  onOpenChange,
  leadId,
  revisionId,
  apiBase,
  authHeader,
  onSent,
  mode = 'edit',
  inline = false,
}) {
  const [loading, setLoading] = useState(false);
  const [sending, setSending] = useState(false);
  const [saving, setSaving] = useState(false);
  const [previewing, setPreviewing] = useState(false);
  const [templates, setTemplates] = useState([]);
  const [templateId, setTemplateId] = useState('motor');
  const [fields, setFields] = useState(null);
  const [toEmail, setToEmail] = useState('');
  const [ccEmail, setCcEmail] = useState('');
  const [subject, setSubject] = useState('');
  const [message, setMessage] = useState('');
  const [attachments, setAttachments] = useState([]);
  const [saved, setSaved] = useState(false);
  const [loadError, setLoadError] = useState('');
  const [templateChosen, setTemplateChosen] = useState(false);
  const draftSeq = useRef(0);

  const inputClass = 'h-9 text-sm';
  const textareaClass =
    'w-full rounded-md border border-input bg-background px-3 py-2 text-sm shadow-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring';

  const loadDraft = async (tid) => {
    if (!leadId || !revisionId) return;
    const requestedTemplate = tid || templateId || 'motor';
    const requestedRevision = revisionId;
    const seq = draftSeq.current + 1;
    draftSeq.current = seq;
    setLoading(true);
    setLoadError('');
    try {
      const { data } = await axios.post(
        `${apiBase}/leads/${leadId}/offer-letter/draft`,
        { revision_id: requestedRevision, template_id: requestedTemplate },
        { headers: authHeader() },
      );
      if (seq !== draftSeq.current) return;
      const returnedTemplate = data.fields?.template_id || requestedTemplate;
      if (returnedTemplate !== requestedTemplate) {
        const messageText = 'Could not switch the offer template. Choose the template again.';
        setLoadError(messageText);
        toast.error(messageText);
        return;
      }
      setFields(data.fields);
      setTemplateId(returnedTemplate);
      setToEmail(data.to_email || '');
      setCcEmail(data.cc_email || data.sender_email || '');
      setSubject(data.subject || '');
      setMessage(data.message || '');
      setAttachments(Array.isArray(data.attachments) ? data.attachments : []);
      setSaved(Boolean(data.saved));
      if (Array.isArray(data.templates)) setTemplates(data.templates);
    } catch (err) {
      if (seq !== draftSeq.current) return;
      const messageText = getApiErrorMessage(err, 'Could not load the offer draft');
      setLoadError(messageText);
      toast.error(messageText);
    } finally {
      if (seq === draftSeq.current) setLoading(false);
    }
  };

  useEffect(() => {
    if (!open) return undefined;
    draftSeq.current += 1;
    setFields(null);
    setLoadError('');
    setTemplateChosen(false);
    setLoading(false);
    let active = true;
    (async () => {
      try {
        const { data } = await axios.get(`${apiBase}/leads/${leadId}/offer-letter/templates`, {
          headers: authHeader(),
        });
        if (active) setTemplates(Array.isArray(data?.templates) ? data.templates : []);
      } catch {
        if (active) {
          setTemplates([
            { id: 'motor', name: 'Motor / equipment offer', description: 'Techno-commercial letter with line items.' },
            { id: 'chemical', name: 'Chemical / treatment proposal', description: 'Treatment proposal with dosing and price schedule.' },
          ]);
        }
      }
    })();
    return () => {
      active = false;
    };
    // intentionally only when dialog opens / revision changes
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, leadId, revisionId]);

  const setF = (key, value) => setFields((prev) => (prev ? { ...prev, [key]: value } : prev));

  const isChemical = (fields?.template_id || templateId) === 'chemical';

  const lineItems = useMemo(() => fields?.line_items || [], [fields]);
  const products = useMemo(() => fields?.products || [], [fields]);

  const switchTemplate = async (tid) => {
    if (!tid) return;
    setTemplateId(tid);
    setTemplateChosen(true);
    setFields(null);
    await loadDraft(tid);
  };

  const templateChoices = templates.length ? templates : [
    { id: 'motor', name: 'Motor / equipment offer', description: 'Techno-commercial letter with line items.' },
    { id: 'chemical', name: 'Chemical / treatment proposal', description: 'Treatment proposal with dosing and price schedule.' },
  ];

  const previewPdf = async () => {
    if (!fields) return;
    setPreviewing(true);
    try {
      const { data } = await axios.post(
        `${apiBase}/leads/${leadId}/offer-letter/preview`,
        { fields },
        { headers: authHeader(), responseType: 'blob' },
      );
      const url = URL.createObjectURL(new Blob([data], { type: 'application/pdf' }));
      window.open(url, '_blank', 'noopener,noreferrer');
      setTimeout(() => URL.revokeObjectURL(url), 60_000);
    } catch (err) {
      toast.error(getApiErrorMessage(err, 'Could not preview the PDF'));
    } finally {
      setPreviewing(false);
    }
  };

  const saveTemplate = async () => {
    if (!fields) return;
    setSaving(true);
    try {
      const { data } = await axios.post(
        `${apiBase}/leads/${leadId}/offer-letter/save`,
        {
          revision_id: revisionId,
          fields,
          to_email: toEmail.trim() || null,
          cc_email: ccEmail.trim() || null,
          subject,
          message,
        },
        { headers: authHeader() },
      );
      setSaved(true);
      toast.success(data?.message || 'Offer template saved');
      onSent?.(data);
    } catch (err) {
      toast.error(getApiErrorMessage(err, 'Could not save the offer template'));
    } finally {
      setSaving(false);
    }
  };

  const sendOffer = async (asAttached = false) => {
    if (!asAttached && !fields) return;
    if (!String(toEmail || '').trim() || !String(toEmail).includes('@')) {
      toast.error('Enter a valid client email');
      return;
    }
    setSending(true);
    try {
      const { data } = await axios.post(
        `${apiBase}/leads/${leadId}/offer-letter/send`,
        {
          revision_id: revisionId,
          fields: asAttached ? null : fields,
          to_email: toEmail.trim(),
          cc_email: ccEmail.trim() || null,
          subject,
          message,
          send_attached: asAttached,
        },
        { headers: authHeader() },
      );
      toast.success(data?.message || 'Offer emailed');
      onSent?.(data);
      onOpenChange?.(false);
    } catch (err) {
      toast.error(getApiErrorMessage(err, 'Could not send the offer'));
    } finally {
      setSending(false);
    }
  };

  const editor = (
    <>
        <div className="flex items-start justify-between gap-3">
          <h2 className="text-lg font-semibold text-foreground">{mode === 'send' ? 'Send this offer' : 'Edit offer template'}</h2>
          <Button type="button" variant="ghost" size="sm" disabled={sending} onClick={() => onOpenChange?.(false)}>
            Close
          </Button>
        </div>

        <div className="space-y-3">
          <p className="text-sm text-foreground">Select the offer template for this letter. The letterhead stays the same. The content changes with the template you choose.</p>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            {templateChoices.map((template) => {
              const selected = templateChosen && templateId === template.id;
              return (
                <button
                  key={template.id}
                  type="button"
                  disabled={sending}
                  className={cn(
                    'rounded-xl border p-4 text-left',
                    selected
                      ? 'border-indigo-500 bg-indigo-50'
                      : 'border-indigo-200 bg-white hover:border-indigo-400 hover:bg-indigo-50',
                  )}
                  onClick={() => switchTemplate(template.id)}
                >
                  <p className="text-sm font-semibold text-indigo-900">{template.name}</p>
                  <p className="mt-1 text-xs text-muted-foreground">{template.description || 'Use this offer format.'}</p>
                </button>
              );
            })}
          </div>
        </div>

        {!templateChosen ? null : loading || (!fields && !loadError) ? (
          <div className="flex items-center justify-center gap-2 py-16 text-sm text-muted-foreground">
            <Loader2 className="h-4 w-4 animate-spin" />
            Preparing offer draft…
          </div>
        ) : loadError && !fields ? (
          <div className="space-y-3 py-10 text-center">
            <p className="text-sm text-rose-700">{loadError}</p>
            <Button type="button" variant="outline" onClick={() => loadDraft(templateId || 'motor')}>
              Try again
            </Button>
          </div>
        ) : (
          <div className="space-y-4">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <Field id="offer-template" label="Offer template">
                <select
                  id="offer-template"
                  value={fields.template_id || templateId}
                  onChange={(e) => switchTemplate(e.target.value)}
                  className="h-9 w-full rounded-md border border-input bg-card px-2 text-sm"
                  disabled={sending || loading}
                >
                  {templateChoices.map((t) => (
                    <option key={t.id} value={t.id}>{t.name}</option>
                  ))}
                </select>
              </Field>
              <Field id="offer-no" label="Offer / REF no.">
                <Input id="offer-no" className={inputClass} value={fields.offer_no || ''} onChange={(e) => setF('offer_no', e.target.value)} disabled={sending} />
              </Field>
              <Field id="offer-date" label="Offer date">
                <Input id="offer-date" className={inputClass} value={fields.offer_date || ''} onChange={(e) => setF('offer_date', e.target.value)} disabled={sending} />
              </Field>
              {isChemical ? (
                <Field id="offer-rev" label="Revision">
                  <Input id="offer-rev" className={inputClass} value={fields.revision || ''} onChange={(e) => setF('revision', e.target.value)} disabled={sending} />
                </Field>
              ) : null}
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <Field id="client-name" label="Client name">
                <Input id="client-name" className={inputClass} value={fields.client_name || ''} onChange={(e) => setF('client_name', e.target.value)} disabled={sending} />
              </Field>
              <Field id="kind-attn" label="Kind Attn">
                <Input id="kind-attn" className={inputClass} value={fields.kind_attn || ''} onChange={(e) => setF('kind_attn', e.target.value)} disabled={sending} />
              </Field>
              <Field id="client-address" label="Client address" className="sm:col-span-2">
                <textarea
                  id="client-address"
                  rows={3}
                  className={textareaClass}
                  value={fields.client_address || ''}
                  onChange={(e) => setF('client_address', e.target.value)}
                  disabled={sending}
                />
              </Field>
              {isChemical ? (
                <Field id="proposal-title" label="Proposal title" className="sm:col-span-2">
                  <Input id="proposal-title" className={inputClass} value={fields.proposal_title || ''} onChange={(e) => setF('proposal_title', e.target.value)} disabled={sending} />
                </Field>
              ) : null}
              <Field id="offer-subject" label="Subject" className="sm:col-span-2">
                <Input id="offer-subject" className={inputClass} value={fields.subject || ''} onChange={(e) => setF('subject', e.target.value)} disabled={sending} />
              </Field>
              <Field id="intro-text" label="Opening paragraph" className="sm:col-span-2">
                <textarea id="intro-text" rows={3} className={textareaClass} value={fields.intro_text || ''} onChange={(e) => setF('intro_text', e.target.value)} disabled={sending} />
              </Field>
              <Field id="closing-text" label="Closing paragraph" className="sm:col-span-2">
                <textarea id="closing-text" rows={2} className={textareaClass} value={fields.closing_text || ''} onChange={(e) => setF('closing_text', e.target.value)} disabled={sending} />
              </Field>
            </div>

            {!isChemical ? (
              <section className="space-y-2">
                <div className="flex items-center justify-between">
                  <h3 className="text-sm font-semibold text-foreground">Line items</h3>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    className="h-8"
                    disabled={sending}
                    onClick={() => setF('line_items', [...lineItems, emptyMotorLine()])}
                  >
                    <Plus className="mr-1 h-3.5 w-3.5" /> Add row
                  </Button>
                </div>
                <div className="overflow-x-auto rounded-lg border border-border">
                  <table className="w-full text-sm">
                    <thead className="bg-muted">
                      <tr>
                        <th className="p-2 text-left">Description</th>
                        <th className="p-2 text-left w-20">Qty</th>
                        <th className="p-2 text-left w-20">UOM</th>
                        <th className="p-2 text-left w-28">Unit price</th>
                        <th className="w-10" />
                      </tr>
                    </thead>
                    <tbody>
                      {lineItems.map((row, idx) => (
                        <tr key={`li-${idx}`} className="border-t border-border">
                          <td className="p-1">
                            <textarea
                              rows={2}
                              className={textareaClass}
                              value={row.description || ''}
                              disabled={sending}
                              onChange={(e) => {
                                const next = [...lineItems];
                                next[idx] = { ...row, description: e.target.value };
                                setF('line_items', next);
                              }}
                            />
                          </td>
                          <td className="p-1">
                            <Input
                              type="number"
                              className={inputClass}
                              value={row.qty}
                              disabled={sending}
                              onChange={(e) => {
                                const next = [...lineItems];
                                next[idx] = { ...row, qty: Number(e.target.value) };
                                setF('line_items', next);
                              }}
                            />
                          </td>
                          <td className="p-1">
                            <Input
                              className={inputClass}
                              value={row.uom || ''}
                              disabled={sending}
                              onChange={(e) => {
                                const next = [...lineItems];
                                next[idx] = { ...row, uom: e.target.value };
                                setF('line_items', next);
                              }}
                            />
                          </td>
                          <td className="p-1">
                            <Input
                              type="number"
                              className={inputClass}
                              value={row.unit_price}
                              disabled={sending}
                              onChange={(e) => {
                                const next = [...lineItems];
                                next[idx] = { ...row, unit_price: Number(e.target.value) };
                                setF('line_items', next);
                              }}
                            />
                          </td>
                          <td className="p-1 text-center">
                            <button
                              type="button"
                              className="rounded p-1 text-rose-500 hover:bg-rose-50"
                              disabled={sending || lineItems.length <= 1}
                              onClick={() => setF('line_items', lineItems.filter((_, i) => i !== idx))}
                              aria-label="Remove line"
                            >
                              <Trash2 className="h-4 w-4" />
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            ) : (
              <section className="space-y-2">
                <div className="flex items-center justify-between">
                  <h3 className="text-sm font-semibold text-foreground">Chemical products</h3>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    className="h-8"
                    disabled={sending}
                    onClick={() => setF('products', [...products, emptyChemProduct()])}
                  >
                    <Plus className="mr-1 h-3.5 w-3.5" /> Add product
                  </Button>
                </div>
                <div className="space-y-3">
                  {products.map((row, idx) => (
                    <div key={`cp-${idx}`} className="rounded-lg border border-border p-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
                      <Field id={`p-name-${idx}`} label="Product" className="sm:col-span-2">
                        <Input
                          id={`p-name-${idx}`}
                          className={inputClass}
                          value={row.product || ''}
                          disabled={sending}
                          onChange={(e) => {
                            const next = [...products];
                            next[idx] = { ...row, product: e.target.value };
                            setF('products', next);
                          }}
                        />
                      </Field>
                      <Field id={`p-ppm-${idx}`} label="ppm">
                        <Input id={`p-ppm-${idx}`} className={inputClass} value={row.ppm || ''} disabled={sending} onChange={(e) => { const next = [...products]; next[idx] = { ...row, ppm: e.target.value }; setF('products', next); }} />
                      </Field>
                      <Field id={`p-freq-${idx}`} label="Freq">
                        <Input id={`p-freq-${idx}`} className={inputClass} value={row.freq || ''} disabled={sending} onChange={(e) => { const next = [...products]; next[idx] = { ...row, freq: e.target.value }; setF('products', next); }} />
                      </Field>
                      <Field id={`p-fn-${idx}`} label="Function" className="sm:col-span-2">
                        <Input id={`p-fn-${idx}`} className={inputClass} value={row.function || ''} disabled={sending} onChange={(e) => { const next = [...products]; next[idx] = { ...row, function: e.target.value }; setF('products', next); }} />
                      </Field>
                      <Field id={`p-qty-${idx}`} label="Qty / dose">
                        <Input id={`p-qty-${idx}`} className={inputClass} value={row.qty_per_dose || ''} disabled={sending} onChange={(e) => { const next = [...products]; next[idx] = { ...row, qty_per_dose: e.target.value }; setF('products', next); }} />
                      </Field>
                      <Field id={`p-pack-${idx}`} label="Pack size">
                        <Input id={`p-pack-${idx}`} className={inputClass} value={row.pack_size || ''} disabled={sending} onChange={(e) => { const next = [...products]; next[idx] = { ...row, pack_size: e.target.value }; setF('products', next); }} />
                      </Field>
                      <Field id={`p-price-${idx}`} label="Price / kg">
                        <Input id={`p-price-${idx}`} type="number" className={inputClass} value={row.price_per_kg} disabled={sending} onChange={(e) => { const next = [...products]; next[idx] = { ...row, price_per_kg: Number(e.target.value) }; setF('products', next); }} />
                      </Field>
                      <Field id={`p-day-${idx}`} label="Cost / day">
                        <Input id={`p-day-${idx}`} type="number" className={inputClass} value={row.cost_per_day} disabled={sending} onChange={(e) => { const next = [...products]; next[idx] = { ...row, cost_per_day: Number(e.target.value) }; setF('products', next); }} />
                      </Field>
                      <Field id={`p-month-${idx}`} label="Cost / month">
                        <Input id={`p-month-${idx}`} type="number" className={inputClass} value={row.cost_per_month} disabled={sending} onChange={(e) => { const next = [...products]; next[idx] = { ...row, cost_per_month: Number(e.target.value) }; setF('products', next); }} />
                      </Field>
                      <div className="sm:col-span-4 flex justify-end">
                        <Button type="button" size="sm" variant="ghost" className="h-8 text-rose-600" disabled={sending || products.length <= 1} onClick={() => setF('products', products.filter((_, i) => i !== idx))}>
                          <Trash2 className="mr-1 h-3.5 w-3.5" /> Remove
                        </Button>
                      </div>
                    </div>
                  ))}
                </div>
              </section>
            )}

            <section className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <h3 className="sm:col-span-2 text-sm font-semibold text-foreground">Commercial terms</h3>
              <Field id="price-basis" label="Price basis" className="sm:col-span-2">
                <Input id="price-basis" className={inputClass} value={fields.price_basis || ''} onChange={(e) => setF('price_basis', e.target.value)} disabled={sending} />
              </Field>
              <Field id="taxes" label="Taxes & duties" className="sm:col-span-2">
                <Input id="taxes" className={inputClass} value={fields.taxes || ''} onChange={(e) => setF('taxes', e.target.value)} disabled={sending} />
              </Field>
              <Field id="freight" label="Freight" className="sm:col-span-2">
                <Input id="freight" className={inputClass} value={fields.freight || ''} onChange={(e) => setF('freight', e.target.value)} disabled={sending} />
              </Field>
              {!isChemical ? (
                <>
                  <Field id="packing" label="P&F" className="sm:col-span-2">
                    <Input id="packing" className={inputClass} value={fields.packing || ''} onChange={(e) => setF('packing', e.target.value)} disabled={sending} />
                  </Field>
                  <Field id="delivery" label="Delivery" className="sm:col-span-2">
                    <Input id="delivery" className={inputClass} value={fields.delivery || ''} onChange={(e) => setF('delivery', e.target.value)} disabled={sending} />
                  </Field>
                  <Field id="warranty" label="Warranty" className="sm:col-span-2">
                    <Input id="warranty" className={inputClass} value={fields.warranty || ''} onChange={(e) => setF('warranty', e.target.value)} disabled={sending} />
                  </Field>
                </>
              ) : null}
              <Field id="payment" label="Payment terms" className="sm:col-span-2">
                <Input id="payment" className={inputClass} value={fields.payment_terms || ''} onChange={(e) => setF('payment_terms', e.target.value)} disabled={sending} />
              </Field>
              <Field id="validity" label="Validity" className="sm:col-span-2">
                <Input id="validity" className={inputClass} value={fields.validity || ''} onChange={(e) => setF('validity', e.target.value)} disabled={sending} />
              </Field>
            </section>

            <section className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <h3 className="sm:col-span-3 text-sm font-semibold text-foreground">Signatory</h3>
              <Field id="sig-name" label="Name">
                <Input id="sig-name" className={inputClass} value={fields.signatory_name || ''} onChange={(e) => setF('signatory_name', e.target.value)} disabled={sending} />
              </Field>
              <Field id="sig-phone" label="Phone">
                <Input id="sig-phone" className={inputClass} value={fields.signatory_phone || ''} onChange={(e) => setF('signatory_phone', e.target.value)} disabled={sending} />
              </Field>
              <Field id="sig-email" label="Email">
                <Input id="sig-email" className={inputClass} value={fields.signatory_email || ''} onChange={(e) => setF('signatory_email', e.target.value)} disabled={sending} />
              </Field>
            </section>

            <section className="grid grid-cols-1 gap-3 sm:grid-cols-2 rounded-lg border border-indigo-200 bg-indigo-50/40 p-3">
              <h3 className="sm:col-span-2 text-sm font-semibold text-indigo-900">Email</h3>
              <Field id="to-email" label="Client email *">
                <Input id="to-email" type="email" className={inputClass} value={toEmail} onChange={(e) => setToEmail(e.target.value)} disabled={sending} placeholder="client@company.com" />
              </Field>
              <Field id="cc-email" label="CC (optional)">
                <Input id="cc-email" type="email" className={inputClass} value={ccEmail} onChange={(e) => setCcEmail(e.target.value)} disabled={sending} />
              </Field>
              <Field id="mail-subject" label="Email subject" className="sm:col-span-2">
                <Input id="mail-subject" className={inputClass} value={subject} onChange={(e) => setSubject(e.target.value)} disabled={sending} />
              </Field>
              <Field id="mail-body" label="Email message" className="sm:col-span-2">
                <textarea id="mail-body" rows={4} className={textareaClass} value={message} onChange={(e) => setMessage(e.target.value)} disabled={sending} />
              </Field>
            </section>

            {saved ? (
              <p className="text-xs text-emerald-700">This saved offer template will be sent as it is unless you change it.</p>
            ) : (
              <p className="text-xs text-muted-foreground">Edit the template, save it, then send the same offer.</p>
            )}

            {attachments.length ? (
              <div className="rounded-lg border border-border px-3 py-2">
                <p className="text-xs font-semibold text-foreground">Attached offer file</p>
                <p className="mt-1 text-xs text-muted-foreground">
                  {attachments.map((file) => file.file_name || 'Offer attachment').join(', ')}
                </p>
                <Button
                  type="button"
                  variant="outline"
                  className="mt-2 h-8 text-xs"
                  disabled={sending || saving}
                  onClick={() => sendOffer(true)}
                >
                  Send attached offer as it is
                </Button>
              </div>
            ) : null}

            <div className="flex flex-wrap justify-end gap-2 border-t border-border pt-3">
              <Button type="button" variant="outline" disabled={sending || saving || previewing} onClick={previewPdf}>
                {previewing ? <Loader2 className="mr-1.5 h-4 w-4 animate-spin" /> : <Eye className="mr-1.5 h-4 w-4" />}
                Preview PDF
              </Button>
              <Button type="button" variant="outline" disabled={sending || saving} onClick={saveTemplate}>
                {saving ? <Loader2 className="mr-1.5 h-4 w-4 animate-spin" /> : null}
                {saving ? 'Saving…' : 'Save template'}
              </Button>
              <Button type="button" disabled={sending || saving} onClick={() => sendOffer(false)}>
                {sending ? <Loader2 className="mr-1.5 h-4 w-4 animate-spin" /> : <Send className="mr-1.5 h-4 w-4" />}
                {sending ? 'Sending…' : 'Send this offer'}
              </Button>
            </div>
          </div>
        )}
    </>
  );

  if (!open) return null;

  if (inline) {
    return (
      <div className="rounded-xl border border-indigo-200 bg-card p-4 space-y-4">
        {editor}
      </div>
    );
  }

  return (
    <Dialog open={open} onOpenChange={(next) => { if (!sending) onOpenChange?.(next); }}>
      <DialogContent className="max-w-4xl max-h-[92vh] overflow-y-auto" hideClose={sending}>
        {editor}
      </DialogContent>
    </Dialog>
  );
}

export default SendOfferDialog;
