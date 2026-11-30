<template>
  <q-page padding class="q-gutter-y-lg">
    <div class="row items-center justify-between">
      <div class="text-h4">Introduktioner & Workshops</div>
      <q-btn flat icon="mdi-refresh" label="Uppdatera" @click="fetchOverview" :loading="loading" />
    </div>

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
                <span v-if="cat.user_queue_position" class="text-primary text-weight-bold q-ml-sm">
                  • Du har plats #{{ cat.user_queue_position }} i kön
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
                  {{ session.seats_left > 0 ? `${session.seats_left}/${session.max_seats} platser kvar` : 'Fullbokat' }}
                </q-badge>
              </div>

              <div class="text-h6 q-mt-sm">
                {{ session.title || session.category_name }}
              </div>

              <div class="text-body2 q-mt-sm">
                <div><strong>Datum & tid:</strong> {{ formatDate(session.start_time) }} – {{ formatTime(session.end_time) }}</div>
                <div><strong>Plats / Rum:</strong> {{ session.room }}</div>
                <div v-if="session.leader_name"><strong>Ledare:</strong> {{ session.leader_name }}</div>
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
              <!-- Om användaren redan är bokad -->
              <template v-if="session.user_booking">
                <q-chip
                  :color="session.user_booking.status === 'CONFIRMED' ? 'positive' : 'warning'"
                  text-color="white"
                  icon="mdi-check-circle"
                >
                  {{ session.user_booking.status === 'CONFIRMED' ? 'Bekräftad plats' : 'På reservlistan' }}
                </q-chip>
                <q-btn
                  flat
                  color="negative"
                  label="Avboka"
                  :disable="session.is_locked"
                  @click="cancelBooking(session.user_booking.id)"
                />
              </template>

              <!-- Om användaren inte är bokad -->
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
  </q-page>
</template>

<script>
import axios from 'axios';

export default {
  name: 'WorkshopsPage',
  data() {
    return {
      loading: false,
      categories: [],
      sessions: [],
    };
  },
  mounted() {
    this.fetchOverview();
  },
  methods: {
    async fetchOverview() {
      this.loading = true;
      try {
        const res = await axios.get('/api/workshops/overview/');
        this.categories = res.data.categories;
        this.sessions = res.data.sessions;
      } catch (err) {
        this.$q.notify({ type: 'negative', message: 'Kunde inte hämta introduktioner.' });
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