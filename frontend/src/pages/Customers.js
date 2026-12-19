import { SearchSelect } from '@/components/ui/search-select';
import React, { useState, useEffect } from 'react';
import axios from 'axios';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Card } from '@/components/ui/card';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { useRegisterPageHeader } from '@/contexts/PageHeaderContext';
import { toast } from 'sonner';
import { Plus, Edit, Trash2, Search, Mail, Phone, MapPin, Building2, Store, X } from 'lucide-react';
import { API_ENDPOINT } from '@/lib/apiConfig';
import { useAuth } from '@/contexts/AuthContext';
import { userCanManageAnyRecord, userHasPermission } from '@/lib/permissions';
import { getApiErrorMessage } from '@/lib/apiErrors';

const API = API_ENDPOINT;

const authHeaders = () => ({ headers: { Authorization: `Bearer ${localStorage.getItem('token')}` } });

function customerPrimaryContact(customer) {
  const list = customer?.contacts || [];
  if (!list.length) return null;
  return list.find((c) => c.is_primary === 1 || c.is_primary === true) || list[0];
}

function customerPrimaryAddress(customer) {
  const list = customer?.addresses || [];
  if (!list.length) return null;
  return list.find((a) => a.is_primary === 1 || a.is_primary === true) || list[0];
}

function customerDisplayPhone(customer) {
  if (customer?.phone) return customer.phone;
  return customerPrimaryContact(customer)?.phone || '';
}

function customerDisplayEmail(customer) {
  if (customer?.email) return customer.email;
  return customerPrimaryContact(customer)?.email || '';
}

function customerDisplayCity(customer) {
  if (customer?.city) return customer.city;
  return customerPrimaryAddress(customer)?.city || '';
}

const ENTITY_CUSTOMER = 0;
const ENTITY_VENDOR = 1;

function normalizeLedgerName(value) {
  return (value || '').trim().replace(/\s+/g, ' ').toLowerCase();
}

function normalizeGst(value) {
  return (value || '').replace(/[^a-zA-Z0-9]/g, '').toUpperCase();
}

function findLedgerDuplicate(records, { companyName, gstNumber, excludeId, label }) {
  const nameKey = normalizeLedgerName(companyName);
  const gstKey = normalizeGst(gstNumber);
  const kind = (label || 'record').toLowerCase();
  for (const row of records) {
    if (excludeId && row.id === excludeId) continue;
    if (nameKey && normalizeLedgerName(row.company_name) === nameKey) {
      return `A ${kind} named "${(row.company_name || '').trim()}" already exists (${row.customer_id}).`;
    }
    if (gstKey && normalizeGst(row.gst_number) === gstKey) {
      return `GST number ${gstKey} is already used by ${kind} ${row.customer_id} (${row.company_name}).`;
    }
  }
  return '';
}

export const Customers = () => {
  const { user } = useAuth();
  const canManageRecords = userCanManageAnyRecord(user) || userHasPermission(user, 'customers');
  const [activeTab, setActiveTab] = useState('customer');
  const [records, setRecords] = useState([]);
  const [filteredRecords, setFilteredRecords] = useState([]);
  const [searchTerm, setSearchTerm] = useState('');
  const [loading, setLoading] = useState(true);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [editingRecord, setEditingRecord] = useState(null);
  const [dialogEntityType, setDialogEntityType] = useState(ENTITY_CUSTOMER);
  const [loadError, setLoadError] = useState('');

  const entityType = activeTab === 'vendor' ? ENTITY_VENDOR : ENTITY_CUSTOMER;
  const entityLabel = activeTab === 'vendor' ? 'Vendor' : 'Customer';
  const entityLabelLower = entityLabel.toLowerCase();
  const dialogEntityLabel =
    editingRecord?.entity_type === ENTITY_VENDOR || (!editingRecord && dialogEntityType === ENTITY_VENDOR)
      ? 'Vendor'
      : 'Customer';
  const dialogEntityLabelLower = dialogEntityLabel.toLowerCase();

  const openAddDialog = (type) => {
    resetForm();
    setDialogEntityType(type);
    setEditingRecord(null);
    setDialogOpen(true);
  };

  const [formData, setFormData] = useState({
    company_name: '',
    gst_number: '',
    contact_person_name: '',
    phone: '',
    email: '',
    address_line: '',
    city: '',
    state: '',
    pincode: '',
    country: 'India',
    status: 'Active',
    contacts: [{ contact_person_name: '', designation: '', phone: '', email: '', is_primary: 0 }],
    addresses: [{ address_line: '', city: '', state: '', pincode: '', country: 'India', is_primary: 0 }]
  });

  const recordsForActiveTab = React.useMemo(() => {
    return records.filter((row) => {
      const rowType = row.entity_type === 1 || row.entity_type === '1' ? 1 : 0;
      return entityType === ENTITY_VENDOR ? rowType === 1 : rowType === 0;
    });
  }, [records, entityType]);

  useEffect(() => {
    setSearchTerm('');
    setRecords([]);
    setFilteredRecords([]);
    setLoading(true);
    fetchRecords(entityType);
  }, [entityType, activeTab]);

  useEffect(() => {
    const term = searchTerm.toLowerCase();
    const includes = (value) => String(value || '').toLowerCase().includes(term);
    const filtered = recordsForActiveTab.filter((cust) =>
      includes(cust.company_name) ||
      includes(cust.contact_person_name) ||
      includes(customerDisplayEmail(cust)) ||
      includes(customerDisplayPhone(cust)) ||
      includes(customerDisplayCity(cust)) ||
      includes(cust.customer_id)
    );
    setFilteredRecords(filtered);
  }, [searchTerm, recordsForActiveTab]);

  const fetchRecords = async (type = entityType) => {
    try {
      const response = await axios.get(`${API}/customers?entity_type=${type}`, authHeaders());
      const rows = Array.isArray(response.data) ? response.data : [];
      setRecords(rows);
      setFilteredRecords(rows);
      setLoadError('');
      return rows;
    } catch (error) {
      const message = getApiErrorMessage(
        error,
        `Failed to load ${type === ENTITY_VENDOR ? 'vendors' : 'customers'}`
      );
      setRecords([]);
      setFilteredRecords([]);
      setLoadError(message);
      toast.error(message);
      return null;
    } finally {
      setLoading(false);
    }
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    try {
      // Filter out empty contacts (only include if contact_person_name is provided)
      const filteredContacts = formData.contacts
        .filter(contact => contact.contact_person_name && contact.contact_person_name.trim())
        .map(contact => ({
          contact_person_name: contact.contact_person_name,
          designation: contact.designation || null,
          phone: contact.phone || null,
          email: contact.email || null,
          is_primary: contact.is_primary || 0
        }));

      // Filter out empty addresses (only include if address_line is provided)
      const filteredAddresses = formData.addresses
        .filter(address => address.address_line && address.address_line.trim())
        .map(address => ({
          address_line: address.address_line,
          city: address.city || null,
          state: address.state || null,
          pincode: address.pincode || null,
          country: address.country || 'India',
          is_primary: address.is_primary || 0
        }));

      const primaryContact = filteredContacts.find((c) => c.is_primary) || filteredContacts[0];
      const primaryAddress = filteredAddresses.find((a) => a.is_primary) || filteredAddresses[0];

      const dataToSubmit = {
        ...formData,
        contact_person_name: formData.contact_person_name || primaryContact?.contact_person_name || '',
        phone: formData.phone || primaryContact?.phone || null,
        email: formData.email || primaryContact?.email || null,
        address_line: formData.address_line || primaryAddress?.address_line || null,
        city: formData.city || primaryAddress?.city || null,
        state: formData.state || primaryAddress?.state || null,
        pincode: formData.pincode || primaryAddress?.pincode || null,
        country: formData.country || primaryAddress?.country || 'India',
        contacts: filteredContacts,
        addresses: filteredAddresses,
        entity_type: editingRecord?.entity_type ?? dialogEntityType,
      };

      const savedType = editingRecord?.entity_type ?? dialogEntityType;
      const savedLabel = savedType === ENTITY_VENDOR ? 'Vendor' : 'Customer';
      const duplicateMessage = findLedgerDuplicate(recordsForActiveTab, {
        companyName: dataToSubmit.company_name,
        gstNumber: dataToSubmit.gst_number,
        excludeId: editingRecord?.id,
        label: savedLabel,
      });
      if (duplicateMessage) {
        toast.error(duplicateMessage);
        return;
      }

      if (editingRecord) {
        await axios.put(`${API}/customers/${editingRecord.id}`, dataToSubmit, authHeaders());
        toast.success(`${savedLabel} updated successfully`);
      } else {
        await axios.post(`${API}/customers`, dataToSubmit, authHeaders());
        toast.success(`${savedLabel} added successfully`);
      }
      setDialogOpen(false);
      resetForm();
      fetchRecords(savedType);
    } catch (error) {
      console.error('Error:', error);
      toast.error(getApiErrorMessage(error, 'Operation failed'));
    }
  };

  const handleDelete = async (id) => {
    if (!window.confirm(`Are you sure you want to delete this ${entityLabelLower}?`)) return;
    try {
      await axios.delete(`${API}/customers/${id}`, authHeaders());
      toast.success(`${entityLabel} deleted successfully`);
      fetchRecords(entityType);
    } catch (error) {
      toast.error('Failed to delete customer');
    }
  };

  const handleEdit = (customer) => {
    setEditingRecord(customer);
    setDialogEntityType(
      customer.entity_type === 1 || customer.entity_type === '1' ? ENTITY_VENDOR : ENTITY_CUSTOMER
    );
    const contactsData = customer.contacts && customer.contacts.length > 0 
      ? customer.contacts.map(c => ({ contact_person_name: c.contact_person_name, designation: c.designation || '', phone: c.phone || '', email: c.email || '', is_primary: c.is_primary || 0 }))
      : [{ contact_person_name: '', designation: '', phone: '', email: '', is_primary: 0 }];
    
    const addressesData = customer.addresses && customer.addresses.length > 0 
      ? customer.addresses.map(a => ({ address_line: a.address_line, city: a.city || '', state: a.state || '', pincode: a.pincode || '', country: a.country || 'India', is_primary: a.is_primary || 0 }))
      : [{ address_line: '', city: '', state: '', pincode: '', country: 'India', is_primary: 0 }];
    
    setFormData({
      company_name: customer.company_name,
      gst_number: customer.gst_number || '',
      contact_person_name: customer.contact_person_name,
      phone: customer.phone || '',
      email: customer.email || '',
      address_line: customer.address_line || '',
      city: customer.city || '',
      state: customer.state || '',
      pincode: customer.pincode || '',
      country: customer.country || 'India',
      status: customer.status,
      contacts: contactsData,
      addresses: addressesData
    });
    setDialogOpen(true);
  };

  const resetForm = () => {
    setFormData({
      company_name: '',
      gst_number: '',
      contact_person_name: '',
      phone: '',
      email: '',
      address_line: '',
      city: '',
      state: '',
      pincode: '',
      country: 'India',
      status: 'Active',
      contacts: [{ contact_person_name: '', designation: '', phone: '', email: '', is_primary: 0 }],
      addresses: [{ address_line: '', city: '', state: '', pincode: '', country: 'India', is_primary: 0 }]
    });
    setEditingRecord(null);
  };

  const addContact = () => {
    setFormData({
      ...formData,
      contacts: [...formData.contacts, { contact_person_name: '', designation: '', phone: '', email: '', is_primary: 0 }]
    });
  };

  const removeContact = (index) => {
    const updatedContacts = formData.contacts.filter((_, i) => i !== index);
    setFormData({
      ...formData,
      contacts: updatedContacts.length > 0 ? updatedContacts : [{ contact_person_name: '', designation: '', phone: '', email: '', is_primary: 0 }]
    });
  };

  const updateContact = (index, field, value) => {
    const updatedContacts = [...formData.contacts];
    updatedContacts[index][field] = value;
    setFormData({ ...formData, contacts: updatedContacts });
  };

  const addAddress = () => {
    setFormData({
      ...formData,
      addresses: [...formData.addresses, { address_line: '', city: '', state: '', pincode: '', country: 'India', is_primary: 0 }]
    });
  };

  const removeAddress = (index) => {
    const updatedAddresses = formData.addresses.filter((_, i) => i !== index);
    setFormData({
      ...formData,
      addresses: updatedAddresses.length > 0 ? updatedAddresses : [{ address_line: '', city: '', state: '', pincode: '', country: 'India', is_primary: 0 }]
    });
  };

  const updateAddress = (index, field, value) => {
    const updatedAddresses = [...formData.addresses];
    updatedAddresses[index][field] = value;
    setFormData({ ...formData, addresses: updatedAddresses });
  };

  useRegisterPageHeader({
    subtitle: `${recordsForActiveTab.length} total ${entityLabelLower}s`,
    enabled: !loading,
  });

  const ledgerTabs = [
    { id: 'customer', label: 'Customers', icon: Building2 },
    { id: 'vendor', label: 'Vendors', icon: Store },
  ];

  const renderLedgerTable = () => (
    <div className="overflow-x-auto border border-border rounded-lg">
      <table className="w-full text-sm min-w-[640px]">
        <thead>
          <tr className="bg-muted border-b border-border">
            <th className="text-left p-3 font-medium text-foreground">{entityLabel} ID</th>
            <th className="text-left p-3 font-medium text-foreground">Company Name</th>
            <th className="text-left p-3 font-medium text-foreground">Contact Person</th>
            <th className="text-left p-3 font-medium text-foreground">Phone</th>
            <th className="text-left p-3 font-medium text-foreground">Email</th>
            <th className="text-left p-3 font-medium text-foreground">GST Number</th>
            <th className="text-left p-3 font-medium text-foreground">City</th>
            <th className="text-left p-3 font-medium text-foreground">Status</th>
            {canManageRecords && (
              <th className="text-left p-3 font-medium text-foreground">Actions</th>
            )}
          </tr>
        </thead>
        <tbody>
          {filteredRecords.map((customer) => (
            <tr
              key={customer.id}
              className="border-b border-border hover:bg-muted"
              data-testid={`customer-card-${customer.customer_id}`}
            >
              <td className="p-3 font-mono text-foreground">{customer.customer_id}</td>
              <td className="p-3 font-medium text-foreground">{customer.company_name}</td>
              <td className="p-3 text-foreground">{customer.contact_person_name}</td>
              <td className="p-3 text-foreground">
                {customerDisplayPhone(customer) ? (
                  <span className="flex items-center gap-1.5">
                    <Phone className="h-3.5 w-3 text-muted-foreground shrink-0" />
                    {customerDisplayPhone(customer)}
                  </span>
                ) : (
                  '—'
                )}
              </td>
              <td className="p-3 text-foreground">
                {customerDisplayEmail(customer) ? (
                  <span className="flex items-center gap-1.5">
                    <Mail className="h-3.5 w-3 text-muted-foreground shrink-0" />
                    <span className="truncate max-w-[160px]" title={customerDisplayEmail(customer)}>
                      {customerDisplayEmail(customer)}
                    </span>
                  </span>
                ) : (
                  '—'
                )}
              </td>
              <td className="p-3 text-foreground font-mono">{customer.gst_number || '—'}</td>
              <td className="p-3 text-foreground">{customerDisplayCity(customer) || '—'}</td>
              <td className="p-3">
                <span
                  className={`inline-block px-2 py-0.5 rounded text-xs font-medium ${
                    customer.status === 'Active' ? 'bg-green-50 text-green-700' : 'bg-muted text-muted-foreground'
                  }`}
                >
                  {customer.status}
                </span>
              </td>
              {canManageRecords && (
                <td className="p-3">
                  <div className="flex flex-wrap gap-2">
                    <Button
                      variant="outline"
                      size="sm"
                      className="h-8 border-input"
                      onClick={() => handleEdit(customer)}
                      data-testid={`edit-customer-${customer.customer_id}`}
                    >
                      <Edit className="h-3.5 w-3 mr-1" />
                      Edit
                    </Button>
                    <Button
                      variant="outline"
                      size="sm"
                      className="h-8 border-input text-red-600 hover:bg-red-50"
                      onClick={() => handleDelete(customer.id)}
                      data-testid={`delete-customer-${customer.customer_id}`}
                    >
                      <Trash2 className="h-3.5 w-3 mr-1" />
                      Delete
                    </Button>
                  </div>
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );

  const renderLedgerPanel = (tabId) => {
    const isVendor = tabId === 'vendor';
    const panelLabel = isVendor ? 'Vendor' : 'Customer';
    const panelLabelPlural = isVendor ? 'vendors' : 'customers';
    const addType = isVendor ? ENTITY_VENDOR : ENTITY_CUSTOMER;
    const TabIcon = isVendor ? Store : Building2;
    const count = recordsForActiveTab.length;

    return (
      <Card
        key={tabId}
        className="p-5 sm:p-6 overflow-hidden"
      >
        <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
          <div>
            <h3 className="text-sm font-semibold tracking-tight text-foreground flex items-center gap-2">
              <TabIcon className={`h-5 w-5 ${isVendor ? 'text-violet-600' : 'text-primary'}`} />
              {panelLabel} directory
            </h3>
            <p className="text-sm text-muted-foreground mt-1">
              Manage {panelLabelPlural}, contacts, and addresses in one place.
            </p>
          </div>
          <Button
            className="shrink-0"
            data-testid={isVendor ? 'add-vendor-button' : 'add-customer-button'}
            onClick={() => openAddDialog(addType)}
          >
            <Plus className="h-4 w-4 mr-2" />
            Add {panelLabel}
          </Button>
        </div>

        <div className="mb-4 flex flex-col sm:flex-row sm:items-center gap-3">
          <div className="relative flex-1 min-w-[200px]">
            <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground" />
            <Input aria-label={`Search ${panelLabelPlural} by company, contact, email, phone, or ID...`}
              data-testid="customer-search-input"
              placeholder={`Search ${panelLabelPlural} by company, contact, email, phone, or ID...`}
              value={searchTerm}
              onChange={(e) => setSearchTerm(e.target.value)}
              className="pl-10 h-10 rounded-lg border border-input text-foreground"
            />
          </div>
          <p className="text-sm text-muted-foreground sm:ml-auto tabular-nums">
            {loading ? 'Loading…' : `${filteredRecords.length} of ${count} shown`}
          </p>
        </div>

        {loading ? (
          <div className="flex justify-center py-12">
            <div role="status" aria-label="Loading" className="animate-spin rounded-full h-10 w-10 border-2 border-primary/60 border-t-transparent" />
          </div>
        ) : filteredRecords.length === 0 ? (
          <p className="text-center py-12 text-muted-foreground">
            {loadError || `No ${panelLabelPlural} found.`}
          </p>
        ) : (
          renderLedgerTable()
        )}
      </Card>
    );
  };

  if (loading && records.length === 0 && !searchTerm) {
    return (
      <div className="flex items-center justify-center h-64">
        <div role="status" aria-label="Loading" className="h-8 w-8 animate-spin rounded-full border-2 border-muted border-t-primary" />
      </div>
    );
  }

  return (
    <div
      className="space-y-5 sm:space-y-6"
      data-testid="customers-page"
    >
      <Dialog open={dialogOpen} onOpenChange={(open) => {
        setDialogOpen(open);
        if (!open) resetForm();
      }}>
        <DialogContent className="max-w-3xl max-h-[90vh] overflow-y-auto p-0">
              <div className="border-b border-border px-6 py-5">
                <DialogHeader>
                  <DialogTitle className="text-xl font-semibold text-foreground">
                    {editingRecord ? `Edit ${dialogEntityLabel}` : `Add New ${dialogEntityLabel}`}
                  </DialogTitle>
                  <p className="text-muted-foreground text-sm mt-1">
                    {editingRecord
                      ? `Update ${dialogEntityLabelLower} details and save changes`
                      : `Create a new ${dialogEntityLabelLower} profile`}
                  </p>
                </DialogHeader>
              </div>
              <form onSubmit={handleSubmit} className="space-y-6 p-6">
                {/* Basic Information */}
                <div>
                  <h3 className="text-lg font-semibold text-foreground mb-4 flex items-center gap-2">
                    <Building2 className="h-5 w-5 text-accent-foreground" />
                    Basic Information
                  </h3>
                  <div className="grid grid-cols-2 gap-4">
                    <div className="space-y-2">
                      <Label htmlFor="company_name" className="text-sm font-medium text-foreground">Company Name *</Label>
                      <Input
                        id="company_name"
                        data-testid="customer-company-input"
                        value={formData.company_name}
                        onChange={(e) => setFormData({ ...formData, company_name: e.target.value })}
                        required
                        className="border border-input h-11 focus:border-primary/60 focus:ring-2 focus:ring-ring/30"
                      />
                    </div>
                    <div className="space-y-2">
                      <Label htmlFor="gst_number" className="text-sm font-medium text-foreground">GST Number</Label>
                      <Input
                        id="gst_number"
                        data-testid="customer-gst-input"
                        value={formData.gst_number}
                        onChange={(e) => setFormData({ ...formData, gst_number: e.target.value })}
                        placeholder="e.g., 29AAPFX0000A1Z5"
                        className="border border-input h-11 focus:border-primary/60 focus:ring-2 focus:ring-ring/30"
                      />
                    </div>
                    <div className="space-y-2">
                      <Label htmlFor="contact_person_name" className="text-sm font-medium text-foreground">Contact Person Name *</Label>
                      <Input
                        id="contact_person_name"
                        data-testid="customer-contact-person-input"
                        value={formData.contact_person_name}
                        onChange={(e) => setFormData({ ...formData, contact_person_name: e.target.value })}
                        required
                        className="border border-input h-11 focus:border-primary/60 focus:ring-2 focus:ring-ring/30"
                      />
                    </div>
                    <div className="space-y-2">
                      <Label htmlFor="status" className="text-sm font-medium text-foreground">Status</Label>
                      <SearchSelect
                        id="status"
                        data-testid="customer-status-input"
                        value={formData.status}
                        onChange={(e) => setFormData({ ...formData, status: e.target.value })}
                        className="border border-input h-11 rounded-md text-foreground focus:border-primary/60 focus:ring-2 focus:ring-ring/30 px-3"
                      >
                        <option value="Active">Active</option>
                        <option value="Inactive">Inactive</option>
                      </SearchSelect>
                    </div>
                  </div>
                </div>

                {/* Contact Information */}
                <div>
                  <div className="flex items-center justify-between mb-4">
                    <h3 className="text-lg font-semibold text-foreground flex items-center gap-2">
                      <Phone className="h-5 w-5 text-accent-foreground" />
                      Contact Information
                    </h3>
                    <Button
                      type="button"
                      size="sm"
                      className="bg-primary text-white hover:bg-primary/90"
                      onClick={addContact}
                    >
                      <Plus className="h-4 w-4 mr-1" />
                      Add Contact
                    </Button>
                  </div>
                  <div className="space-y-4">
                    {formData.contacts && formData.contacts.map((contact, idx) => (
                      <div key={idx} className="border border-input rounded-lg p-4 bg-muted">
                        <div className="flex justify-between items-center mb-4">
                          <span className="text-sm font-medium text-foreground">Contact #{idx + 1}</span>
                          {formData.contacts.length > 1 && (
                            <Button aria-label="Close"
                              type="button"
                              size="sm"
                              variant="outline"
                              className="h-8 border-red-200 text-red-600 hover:bg-red-50"
                              onClick={() => removeContact(idx)}
                            >
                              <X className="h-4 w-4" />
                            </Button>
                          )}
                        </div>
                        <div className="grid grid-cols-2 gap-4">
                          <div className="space-y-2">
                            <Label htmlFor={`contact_name_${idx}`} className="text-sm font-medium text-foreground">Contact Person Name</Label>
                            <Input
                              id={`contact_name_${idx}`}
                              value={contact.contact_person_name}
                              onChange={(e) => updateContact(idx, 'contact_person_name', e.target.value)}
                              className="border border-input h-11 focus:border-primary/60 focus:ring-2 focus:ring-ring/30"
                            />
                          </div>
                          <div className="space-y-2">
                            <Label htmlFor={`designation_${idx}`} className="text-sm font-medium text-foreground">Designation</Label>
                            <Input
                              id={`designation_${idx}`}
                              value={contact.designation}
                              onChange={(e) => updateContact(idx, 'designation', e.target.value)}
                              placeholder="e.g., Manager, Director"
                              className="border border-input h-11 focus:border-primary/60 focus:ring-2 focus:ring-ring/30"
                            />
                          </div>
                          <div className="space-y-2">
                            <Label htmlFor={`contact_phone_${idx}`} className="text-sm font-medium text-foreground">Phone</Label>
                            <Input
                              id={`contact_phone_${idx}`}
                              value={contact.phone}
                              onChange={(e) => updateContact(idx, 'phone', e.target.value)}
                              placeholder="e.g., +91 9876543210"
                              className="border border-input h-11 focus:border-primary/60 focus:ring-2 focus:ring-ring/30"
                            />
                          </div>
                          <div className="space-y-2">
                            <Label htmlFor={`contact_email_${idx}`} className="text-sm font-medium text-foreground">Email</Label>
                            <Input
                              id={`contact_email_${idx}`}
                              type="email"
                              value={contact.email}
                              onChange={(e) => updateContact(idx, 'email', e.target.value)}
                              className="border border-input h-11 focus:border-primary/60 focus:ring-2 focus:ring-ring/30"
                            />
                          </div>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>

                {/* Address Information */}
                <div>
                  <div className="flex items-center justify-between mb-4">
                    <h3 className="text-lg font-semibold text-foreground flex items-center gap-2">
                      <MapPin className="h-5 w-5 text-accent-foreground" />
                      Address
                    </h3>
                    <Button
                      type="button"
                      size="sm"
                      className="bg-primary text-white hover:bg-primary/90"
                      onClick={addAddress}
                    >
                      <Plus className="h-4 w-4 mr-1" />
                      Add Address
                    </Button>
                  </div>
                  <div className="space-y-4">
                    {formData.addresses && formData.addresses.map((address, idx) => (
                      <div key={idx} className="border border-input rounded-lg p-4 bg-muted">
                        <div className="flex justify-between items-center mb-4">
                          <span className="text-sm font-medium text-foreground">Address #{idx + 1}</span>
                          {formData.addresses.length > 1 && (
                            <Button aria-label="Close"
                              type="button"
                              size="sm"
                              variant="outline"
                              className="h-8 border-red-200 text-red-600 hover:bg-red-50"
                              onClick={() => removeAddress(idx)}
                            >
                              <X className="h-4 w-4" />
                            </Button>
                          )}
                        </div>
                        <div className="grid grid-cols-1 gap-4">
                          <div className="space-y-2">
                            <Label htmlFor={`address_line_${idx}`} className="text-sm font-medium text-foreground">Address Line</Label>
                            <Input
                              id={`address_line_${idx}`}
                              value={address.address_line}
                              onChange={(e) => updateAddress(idx, 'address_line', e.target.value)}
                              placeholder="e.g., Plot 123, Industrial Area"
                              className="border border-input h-11 focus:border-primary/60 focus:ring-2 focus:ring-ring/30"
                            />
                          </div>
                          <div className="grid grid-cols-3 gap-4">
                            <div className="space-y-2">
                              <Label htmlFor={`city_${idx}`} className="text-sm font-medium text-foreground">City</Label>
                              <Input
                                id={`city_${idx}`}
                                value={address.city}
                                onChange={(e) => updateAddress(idx, 'city', e.target.value)}
                                placeholder="e.g., Mumbai"
                                className="border border-input h-11 focus:border-primary/60 focus:ring-2 focus:ring-ring/30"
                              />
                            </div>
                            <div className="space-y-2">
                              <Label htmlFor={`state_${idx}`} className="text-sm font-medium text-foreground">State</Label>
                              <Input
                                id={`state_${idx}`}
                                value={address.state}
                                onChange={(e) => updateAddress(idx, 'state', e.target.value)}
                                placeholder="e.g., Maharashtra"
                                className="border border-input h-11 focus:border-primary/60 focus:ring-2 focus:ring-ring/30"
                              />
                            </div>
                            <div className="space-y-2">
                              <Label htmlFor={`pincode_${idx}`} className="text-sm font-medium text-foreground">Pincode</Label>
                              <Input
                                id={`pincode_${idx}`}
                                value={address.pincode}
                                onChange={(e) => updateAddress(idx, 'pincode', e.target.value)}
                                placeholder="e.g., 400001"
                                className="border border-input h-11 focus:border-primary/60 focus:ring-2 focus:ring-ring/30"
                              />
                            </div>
                          </div>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>

                <div className="flex justify-end gap-3 pt-2">
                  <Button type="button" variant="outline" onClick={() => setDialogOpen(false)} className="border-input text-foreground hover:bg-muted">
                    Cancel
                  </Button>
                  <Button type="submit" data-testid="save-customer-button">
                    {editingRecord ? 'Update' : 'Add'} {dialogEntityLabel}
                  </Button>
                </div>
              </form>
        </DialogContent>
      </Dialog>

      <Card className="p-1.5 sm:p-2">
        <div className="flex gap-1 flex-wrap items-center [&_button]:min-h-[44px]">
          {ledgerTabs.map((tab) => {
            const Icon = tab.icon;
            const on = activeTab === tab.id;
            return (
              <Button
                key={tab.id}
                variant="ghost"
                size="sm"
                className={`rounded-lg gap-2 px-3.5 sm:px-4 transition-colors ${
                  on
                    ? 'bg-indigo-50 text-indigo-800 shadow-sm'
                    : 'text-muted-foreground hover:bg-muted hover:text-foreground'
                }`}
                onClick={() => {
                  if (activeTab === tab.id) return;
                  setActiveTab(tab.id);
                  setDialogOpen(false);
                  resetForm();
                }}
              >
                <Icon className={`h-4 w-4 shrink-0 ${on ? 'text-indigo-600' : 'text-muted-foreground'}`} />
                <span className="font-medium">{tab.label}</span>
              </Button>
            );
          })}
        </div>
      </Card>

      {activeTab === 'customer' && renderLedgerPanel('customer')}
      {activeTab === 'vendor' && renderLedgerPanel('vendor')}
    </div>
  );
};
