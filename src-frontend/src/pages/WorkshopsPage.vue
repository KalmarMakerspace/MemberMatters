<template>
  <q-page padding class="q-gutter-y-lg">
    <div class="row items-center justify-between">
      <div class="text-h4">Introduktioner & Workshops</div>
      <div class="row q-gutter-sm">
        <q-btn
          v-if="isStaff"
          outline
          color="primary"
          icon="mdi-tag-plus"
          label="Ny kategori"
          @click="categoryDialog = true"
        />
        <q-btn
          color="primary"
          icon="mdi-plus"
          label="Skapa pass"
          @click="openCreateDialog"
        />
        <q-btn
          flat
          icon="mdi-refresh"
          label="Uppdatera"
          @click="refreshAll"
          :loading="loading"
        />
      </div>
    </div>

    <!-- Flikar för ledare/admin -->
    <q-tabs
      v-if="isLeader"
      v-model="activeTab"
      dense
      class="text-grey"
      active-color="primary"
      indicator-color="primary"
      align="left"
      narrow-indicator
    >
      <q-tab name="member" label="Medlemsvy" icon="mdi-calendar-account" />
      <q-tab name="leader" label="Ledarvy" icon="mdi-clipboard-check-outline" />
    </q-tabs>

    <q-separator v-if="isLeader" />

    <!-- ==================== MEDLEMSVY ==================== -->
    <div v-if="activeTab === 'member'" class="q-gutter-y-lg">
      <!-- 1-KOLUMNS ÖVERSIKTSWIDGET: Generell förturskö -->
      <q-card bordered flat>
        <q-card-section>
          <div class="text-h6 q-mb-sm">Generell förturskö</div>
          <div class="text-caption text-grey-7 q-mb-md">
            Ställ dig i kö för att få förtur (24–48h) nästa gång ett nytt pass publiceras.
          </div>

          <q-list bordered separator>
            <q-item v-for="cat in categories" :key="cat.id">
              <q-item-section>
                <q-item-label class="text-weight-bold">{{ cat.name }}</q-item-label>
                <q-item-label caption>
                  Totalt i kö: {{ cat.queue_count }} st
                  <span
                    v-if="cat.user_queue_position"
                    class="text-primary text-weight-bold q-ml-sm"
                  >
                    – Du har plats #{{ cat.user_queue_position }} i kön
                  </span>
                </q-item-label>
              </q-item-section>

              <q-item-section side>
                <q-btn
                  v-if="cat.user_queue_position"
                  outline
                  color="negative"
                  size="sm"
                  label="Lämna kö"
                  @click="leaveQueue(cat.id)"
                />
                <q-btn
                  v-else
                  color="primary"
                  size="sm"
                  label="Bevaka / Ställ mig i kö"
                  @click="joinQueue(cat.id)"
                />
              </q-item-section>
            </q-item>
          </q-list>
        </q-card-section>
      </q-card>

      <!-- 2-KOLUMNERS AKTIVITETSKORT: Kommande tillfällen -->
      <div>
        <div class="text-h6 q-mb-md">Kommande tillfällen</div>

        <div v-if="sessions.length === 0 && !loading" class="text-grey-7">
          Det finns inga publicerade introduktioner just nu. Ställ dig gärna i den generella kön ovan!
        </div>

        <div class="row q-col-gutter-md">
          <div
            v-for="session in sessions"
            :key="session.id"
            class="col-12 col-md-6"
          >
            <q-card bordered flat class="full-height column justify-between">
              <q-card-section>
                <div class="row items-center justify-between q-mb-xs">
                  <q-badge color="primary">{{ session.category_name }}</q-badge>
                  <q-badge :color="session.seats_left > 0 ? 'positive' : 'warning'">
                    {{
                      session.seats_left > 0
                        ? `${session.seats_left}/${session.max_seats} platser kvar`
                        : 'Fullbokat'
                    }}
                  </q-badge>
                </div>

                <div class="text-h6 q-mt-sm">
                  {{ session.title || session.category_name }}
                </div>

                <div class="text-body2 q-mt-sm">
                  <div>
                    <strong>Datum & tid:</strong>
                    {{ formatDate(session.start_time) }} – {{ formatTime(session.end_time) }}
                  </div>
                  <div><strong>Plats / Rum:</strong> {{ session.room }}</div>
                  <div v-if="session.leader_contact || session.leader_name">
                    <strong>Ansvarig ledare:</strong>
                    {{ session.leader_contact || session.leader_name }}
                  </div>
                  <div v-if="session.waitlist_count > 0" class="text-grey-8 q-mt-xs">
                    {{ session.waitlist_count }} st på reservlistan till detta pass
                  </div>
                </div>

                <!-- Förtursindikator -->
                <q-banner
                  v-if="session.priority_phase !== 'NONE'"
                  dense
                  rounded
                  class="bg-blue-1 text-blue-10 q-mt-md"
                >
                  <template v-slot:avatar>
                    <q-icon name="mdi-clock-outline" color="primary" />
                  </template>
                  Förtursfas aktiv ({{ session.priority_phase === 'STEP_1' ? 'Steg 1' : 'Steg 2' }}).
                  <span v-if="session.priority_expires_at">
                    Öppnar för nästa steg: {{ formatDate(session.priority_expires_at) }}.
                  </span>
                </q-banner>

                <!-- Behörighetsspärr -->
                <q-banner
                  v-if="!session.user_booking && !session.eligibility.eligible"
                  dense
                  rounded
                  class="bg-orange-1 text-orange-10 q-mt-md"
                >
                  <template v-slot:avatar>
                    <q-icon name="mdi-lock" color="warning" />
                  </template>
                  {{ session.eligibility.reason }}
                </q-banner>
              </q-card-section>

              <q-separator />

              <q-card-actions align="right" class="q-pa-md">
                <template v-if="session.user_booking">
                  <q-chip
                    :color="session.user_booking.status === 'CONFIRMED' ? 'positive' : 'warning'"
                    text-color="white"
                    icon="mdi-check-circle"
                  >
                    {{
                      session.user_booking.status === 'CONFIRMED'
                        ? 'Bekräftad plats'
                        : 'På reservlistan'
                    }}
                  </q-chip>
                  <q-btn
                    flat
                    color="negative"
                    label="Avboka"
                    :disable="session.is_locked"
                    @click="cancelBooking(session.user_booking.id)"
                  />
                </template>

                <template v-else>
                  <q-btn
                    color="primary"
                    :label="session.seats_left > 0 ? 'Boka plats' : 'Ställ mig som reserv'"
                    :disable="!session.eligibility.eligible || session.is_locked"
                    @click="bookSession(session.id)"
                  />
                </template>
              </q-card-actions>
            </q-card>
          </div>
        </div>
      </div>
    </div>

    <!-- ==================== LEDARVY ==================== -->
    <div v-else-if="activeTab === 'leader'" class="q-gutter-y-md">
      <div class="text-h6">Mina pass & närvaroavbockning</div>

      <div v-if="leaderSessions.length === 0 && !loading" class="text-grey-7">
        Inga pass hittades. Klicka på <strong>Skapa pass</strong> uppe till höger för att lägga till ett nytt tillfälle.
      </div>

      <q-list bordered separator v-else>
        <q-item v-for="session in leaderSessions" :key="session.id" class="q-py-md">
          <q-item-section>
            <q-item-label class="row items-center q-gutter-sm">
              <span class="text-subtitle1 text-weight-bold">
                {{ session.title || session.category_name }}
              </span>
              <q-badge color="primary">{{ session.category_name }}</q-badge>
              <q-badge :color="session.is_published ? 'positive' : 'grey-7'">
                {{ session.is_published ? 'Publicerad' : 'Utkast' }}
              </q-badge>
            </q-item-label>
            <q-item-label caption class="q-mt-xs">
              {{ formatDate(session.start_time) }} – {{ formatTime(session.end_time) }}
              • {{ session.room }}
              • Bokade: {{ session.confirmed_count }}/{{ session.max_seats }}
              <span v-if="session.waitlist_count > 0">
                ({{ session.waitlist_count }} reserv)
              </span>
            </q-item-label>
          </q-item-section>

          <q-item-section side>
            <q-btn
              color="primary"
              outline
              icon="mdi-account-group"
              label="Deltagare & närvaro"
              @click="openParticipantsDialog(session)"
            />
          </q-item-section>
        </q-item>
      </q-list>
    </div>

    <!-- ==================== DIALOG: DELTAGARLISTA & NÄRVARO ==================== -->
    <q-dialog v-model="participantsDialog">
      <q-card style="min-width: 500px; max-width: 95vw">
        <q-card-section class="row items-center justify-between">
          <div>
            <div class="text-h6">
              {{ selectedSession?.title || selectedSession?.category_name }}
            </div>
            <div class="text-caption text-grey-7" v-if="selectedSession">
              {{ formatDate(selectedSession.start_time) }} • {{ selectedSession.room }}
            </div>
          </div>
          <q-btn icon="mdi-close" flat round dense v-close-popup />
        </q-card-section>

        <q-separator />

        <q-card-section>
          <div v-if="loadingParticipants" class="row justify-center q-pa-md">
            <q-spinner color="primary" size="2em" />
          </div>

          <div v-else-if="participants.length === 0" class="text-grey-7 q-pa-sm">
            Inga bokade deltagare på detta pass än.
          </div>

          <q-list v-else bordered separator>
            <q-item v-for="p in participants" :key="p.id">
              <q-item-section>
                <q-item-label class="text-weight-bold">{{ p.user_name }}</q-item-label>
                <q-item-label caption>
                  {{ p.user_email }}
                  <q-badge class="q-ml-sm" :color="statusColor(p.status)">
                    {{ statusLabel(p.status) }}
                  </q-badge>
                </q-item-label>
              </q-item-section>

              <q-item-section side>
                <div class="row q-gutter-xs">
                  <q-btn
                    size="sm"
                    :color="p.status === 'ATTENDED' ? 'positive' : 'grey-4'"
                    :text-color="p.status === 'ATTENDED' ? 'white' : 'black'"
                    icon="mdi-check"
                    label="Deltagit"
                    @click="markAttendance(p.id, true)"
                  />
                  <q-btn
                    size="sm"
                    :color="p.status === 'NO_SHOW' ? 'negative' : 'grey-4'"
                    :text-color="p.status === 'NO_SHOW' ? 'white' : 'black'"
                    icon="mdi-close"
                    label="Utebliven"
                    @click="markAttendance(p.id, false)"
                  />
                </div>
              </q-item-section>
            </q-item>
          </q-list>
        </q-card-section>
      </q-card>
    </q-dialog>

    <!-- ==================== DIALOG: SKAPA NYTT PASS / SERIE ==================== -->
    <q-dialog v-model="createDialog">
      <q-card style="min-width: 480px; max-width: 95vw">
        <q-card-section class="row items-center justify-between">
          <div class="text-h6">Skapa nytt introduktionspass</div>
          <q-btn icon="mdi-close" flat round dense v-close-popup />
        </q-card-section>

        <q-separator />

        <q-card-section class="q-gutter-md">
          <q-select
            v-model="newSession.category"
            :options="categoryOptions"
            option-value="value"
            option-label="label"
            emit-value
            map-options
            outlined
            dense
            label="Kategori *"
          />

          <q-input
            v-model="newSession.title"
            outlined
            dense
            label="Titel (valfri – annars används kategorinamn)"
          />

          <div class="row q-col-gutter-sm">
            <div class="col-6">
              <q-input
                v-model="newSession.start_time"
                type="datetime-local"
                outlined
                dense
                label="Starttid *"
              />
            </div>
            <div class="col-6">
              <q-input
                v-model="newSession.end_time"
                type="datetime-local"
                outlined
                dense
                label="Sluttid *"
              />
            </div>
          </div>

          <div class="row q-col-gutter-sm">
            <div class="col-8">
              <q-input v-model="newSession.room" outlined dense label="Plats / Rum *" />
            </div>
            <div class="col-4">
              <q-input
                v-model.number="newSession.max_seats"
                type="number"
                min="1"
                outlined
                dense
                label="Max platser"
              />
            </div>
          </div>

          <q-input
            v-model="newSession.leader_contact"
            outlined
            dense
            label="Ansvarig ledare & kontaktuppgifter *"
            hint="Namn + hur deltagare når dig (t.ex. mejl, telefon eller Discord)"
          />

          <div class="row q-col-gutter-sm">
            <div class="col-7">
              <q-select
                v-model="newSession.repeat"
                :options="repeatOptions"
                emit-value
                map-options
                outlined
                dense
                label="Upprepning"
              />
            </div>
            <div class="col-5" v-if="newSession.repeat !== 'none'">
              <q-input
                v-model.number="newSession.repeat_count"
                type="number"
                min="2"
                max="12"
                outlined
                dense
                label="Antal tillfällen"
              />
            </div>
          </div>

          <div class="column q-gutter-xs">
            <q-checkbox v-model="newSession.publish_now" label="Publicera direkt (startar förtursmotor)" />
            <q-checkbox v-model="newSession.requires_annual_membership" label="Kräver aktivt årsmedlemskap" />
            <q-checkbox v-model="newSession.requires_lab_membership" label="Kräver labbmedlemskap" />
            <q-checkbox v-model="newSession.requires_general_intro" label="Kräver genomförd/bokad Allmän intro" />
            <q-checkbox v-model="newSession.open_for_all" label="Öppen för alla (även icke-medlemmar)" />
          </div>
        </q-card-section>

        <q-separator />

        <q-card-actions align="right" class="q-pa-md">
          <q-btn flat label="Avbryt" v-close-popup />
          <q-btn
            color="primary"
            label="Skapa pass"
            :loading="creatingSession"
            @click="createSession"
          />
        </q-card-actions>
      </q-card>
    </q-dialog>

    <!-- ==================== DIALOG: SKAPA KATEGORI (ADMIN) ==================== -->
    <q-dialog v-model="categoryDialog">
      <q-card style="min-width: 400px; max-width: 95vw">
        <q-card-section class="row items-center justify-between">
          <div class="text-h6">Skapa ny kategori</div>
          <q-btn icon="mdi-close" flat round dense v-close-popup />
        </q-card-section>

        <q-separator />

        <q-card-section class="q-gutter-md">
          <q-input v-model="newCategory.name" outlined dense label="Kategorinamn *" />
          <q-input
            v-model="newCategory.description"
            type="textarea"
            rows="2"
            outlined
            dense
            label="Beskrivning (valfri)"
          />
          <q-checkbox
            v-model="newCategory.is_general_intro"
            label="Är Allmän introduktion (grundkrav)"
          />
        </q-card-section>

        <q-separator />

        <q-card-actions align="right" class="q-pa-md">
          <q-btn flat label="Avbryt" v-close-popup />
          <q-btn
            color="primary"
            label="Skapa kategori"
            :loading="creatingCategory"
            @click="createCategory"
          />
        </q-card-actions>
      </q-card>
    </q-dialog>
  </q-page>
</template>

<script>
import axios from 'axios';

export default {
  name: 'WorkshopsPage',
  data() {
    return {
      loading: false,
      activeTab: 'member',
      isLeader: false,
      isStaff: false,
      categories: [],
      sessions: [],
      leaderSessions: [],

      // Deltagardialog
      participantsDialog: false,
      loadingParticipants: false,
      selectedSession: null,
      participants: [],

      // Skapa pass-dialog
      createDialog: false,
      creatingSession: false,
      newSession: {
        category: null,
        title: '',
        start_time: '',
        end_time: '',
        room: '',
        max_seats: 6,
        leader_contact: '',
        repeat: 'none',
        repeat_count: 1,
        publish_now: true,
        open_for_all: false,
        requires_annual_membership: true,
        requires_lab_membership: false,
        requires_general_intro: false,
      },
      repeatOptions: [
        { label: 'Ingen (enstaka pass)', value: 'none' },
        { label: 'Varje vecka', value: 'weekly' },
        { label: 'Varannan vecka', value: 'biweekly' },
        { label: 'Var 4:e vecka', value: 'monthly' },
      ],

      // Skapa kategori-dialog (admin)
      categoryDialog: false,
      creatingCategory: false,
      newCategory: {
        name: '',
        description: '',
        is_general_intro: false,
      },
    };
  },
  computed: {
    categoryOptions() {
      return this.categories.map((c) => ({ label: c.name, value: c.id }));
    },
  },
  watch: {
    activeTab(val) {
      if (val === 'leader') {
        this.fetchLeaderSessions();
      }
    },
  },
  mounted() {
    this.fetchOverview();
  },
  methods: {
    refreshAll() {
      this.fetchOverview();
      if (this.activeTab === 'leader') {
        this.fetchLeaderSessions();
      }
    },
    async fetchOverview() {
      this.loading = true;
      try {
        const res = await axios.get('/api/workshops/overview/');
        this.isLeader = Boolean(res.data.is_leader);
        this.isStaff = Boolean(res.data.is_staff);
        this.categories = res.data.categories;
        this.sessions = res.data.sessions;
      } catch (err) {
        this.$q.notify({ type: 'negative', message: 'Kunde inte hämta introduktioner.' });
      } finally {
        this.loading = false;
      }
    },
    async fetchLeaderSessions() {
      this.loading = true;
      try {
        const res = await axios.get('/api/workshops/leader/sessions/');
        this.leaderSessions = res.data;
      } catch (err) {
        this.$q.notify({ type: 'negative', message: 'Kunde inte hämta ledarpass.' });
      } finally {
        this.loading = false;
      }
    },
    async bookSession(sessionId) {
      try {
        const res = await axios.post(`/api/workshops/sessions/${sessionId}/book/`);
        this.$q.notify({ type: 'positive', message: res.data.message });
        this.fetchOverview();
      } catch (err) {
        const msg = err.response?.data?.error || 'Kunde inte boka plats.';
        this.$q.notify({ type: 'negative', message: msg });
      }
    },
    async cancelBooking(bookingId) {
      try {
        const res = await axios.post(`/api/workshops/bookings/${bookingId}/cancel/`);
        this.$q.notify({ type: 'info', message: res.data.message });
        this.fetchOverview();
      } catch (err) {
        const msg = err.response?.data?.error || 'Kunde inte avboka.';
        this.$q.notify({ type: 'negative', message: msg });
      }
    },
    async joinQueue(categoryId) {
      try {
        const res = await axios.post(`/api/workshops/categories/${categoryId}/queue/`);
        this.$q.notify({ type: 'positive', message: res.data.message });
        this.fetchOverview();
      } catch (err) {
        this.$q.notify({ type: 'negative', message: 'Kunde inte ställa dig i kön.' });
      }
    },
    async leaveQueue(categoryId) {
      try {
        const res = await axios.delete(`/api/workshops/categories/${categoryId}/queue/`);
        this.$q.notify({ type: 'info', message: res.data.message });
        this.fetchOverview();
      } catch (err) {
        this.$q.notify({ type: 'negative', message: 'Kunde inte lämna kön.' });
      }
    },
    async openParticipantsDialog(session) {
      this.selectedSession = session;
      this.participantsDialog = true;
      this.loadingParticipants = true;
      try {
        const res = await axios.get(`/api/workshops/sessions/${session.id}/participants/`);
        this.participants = res.data;
      } catch (err) {
        this.$q.notify({ type: 'negative', message: 'Kunde inte hämta deltagarlistan.' });
      } finally {
        this.loadingParticipants = false;
      }
    },
    async markAttendance(bookingId, attended) {
      try {
        await axios.post(`/api/workshops/bookings/${bookingId}/attendance/`, { attended });
        this.$q.notify({
          type: 'positive',
          message: attended ? 'Markerad som deltagit (märke utdelat).' : 'Markerad som utebliven.',
        });
        const res = await axios.get(
          `/api/workshops/sessions/${this.selectedSession.id}/participants/`
        );
        this.participants = res.data;
      } catch (err) {
        this.$q.notify({ type: 'negative', message: 'Kunde inte uppdatera närvaro.' });
      }
    },
    openCreateDialog() {
      if (!this.newSession.category && this.categories.length > 0) {
        this.newSession.category = this.categories[0].id;
      }
      this.createDialog = true;
    },
    async createSession() {
      if (
        !this.newSession.category ||
        !this.newSession.start_time ||
        !this.newSession.end_time ||
        !this.newSession.room ||
        !this.newSession.leader_contact.trim()
      ) {
        this.$q.notify({
          type: 'warning',
          message: 'Fyll i kategori, starttid, sluttid, rum samt ansvarig ledare & kontaktuppgifter.',
        });
        return;
      }

      this.creatingSession = true;
      try {
        const payload = {
          ...this.newSession,
          start_time: new Date(this.newSession.start_time).toISOString(),
          end_time: new Date(this.newSession.end_time).toISOString(),
        };
        await axios.post('/api/workshops/sessions/create/', payload);
        this.$q.notify({ type: 'positive', message: 'Passet har skapats!' });
        this.createDialog = false;
        this.newSession.title = '';
        this.newSession.leader_contact = '';
        this.refreshAll();
      } catch (err) {
        const msg = err.response?.data?.error || 'Kunde inte skapa passet. Kontrollera fälten.';
        this.$q.notify({ type: 'negative', message: msg });
      } finally {
        this.creatingSession = false;
      }
    },
    async createCategory() {
      if (!this.newCategory.name.trim()) {
        this.$q.notify({ type: 'warning', message: 'Fyll i ett kategorinamn.' });
        return;
      }
      this.creatingCategory = true;
      try {
        await axios.post('/api/workshops/categories/create/', this.newCategory);
        this.$q.notify({ type: 'positive', message: 'Kategorin har skapats!' });
        this.categoryDialog = false;
        this.newCategory = { name: '', description: '', is_general_intro: false };
        this.refreshAll();
      } catch (err) {
        const msg = err.response?.data?.error || 'Kunde inte skapa kategorin.';
        this.$q.notify({ type: 'negative', message: msg });
      } finally {
        this.creatingCategory = false;
      }
    },
    statusLabel(status) {
      const map = {
        CONFIRMED: 'Bekräftad',
        WAITLIST: 'Reserv',
        ATTENDED: 'Deltagit',
        NO_SHOW: 'Utebliven',
      };
      return map[status] || status;
    },
    statusColor(status) {
      const map = {
        CONFIRMED: 'primary',
        WAITLIST: 'warning',
        ATTENDED: 'positive',
        NO_SHOW: 'negative',
      };
      return map[status] || 'grey';
    },
    formatDate(isoString) {
      if (!isoString) return '';
      return new Date(isoString).toLocaleString('sv-SE', {
        year: 'numeric',
        month: 'short',
        day: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
      });
    },
    formatTime(isoString) {
      if (!isoString) return '';
      return new Date(isoString).toLocaleTimeString('sv-SE', {
        hour: '2-digit',
        minute: '2-digit',
      });
    },
  },
};
</script>