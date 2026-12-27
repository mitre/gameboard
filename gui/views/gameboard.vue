<script setup>
import { inject, ref, onMounted, computed } from "vue";
import { storeToRefs } from "pinia";

const $api = inject("$api");

onMounted(async () => {});

</script>

<script>
import { toast } from "bulma-toast";
import { useDialog } from "@/utils/dialog";
import {
  getHumanFriendlyTimeISO8601,
  b64DecodeUnicode,
} from "@/utils/utils";

// Counts the questions about the board, so that an older answer does not take the place of a newer one
let asked = 0;
let shown = 0;

export default {
  inject: ["$api"],
  data() {
    return {
        redOps: [],
        blueOps: [],
        hosts: [],
        allTactics: {},
        redOperation: {
            id: '',
            state: '',
            points: 0
        },
        blueOperation: {
            id: '',
            state: '',
            points: 0
        },
        access: '',
        dataExchanges: [],
        // The operations that dataExchanges belongs to. Somebody can choose others while the answer about them is on its way
        shownOperations: { red: '', blue: '' },
        exchanges: {
            red: [],
            blue: []
        },
        modal: {
            isOpen: false,
            title: '',
            content: null,
        },
        stats: {
            true_pos: '-',
            false_pos: '-',
            false_neg: '-',
        },
        tactics: [],
        techniques: [],
        selectedHost: '',
        selectedTactic: '',
        selectedTechnique: '',
        detectByGuid: 1,
        detectionID: '',
        huntResults: '',
        linkOutput: '',
        analytic: {name: '', query: ''},
        expandQueries: false,
        generatedQueries: {},
        // While the server works on what this window has sent
        isSending: false,
        refreshTimer: null,
        isLeft: false
    };
  },
  created() {
    const page = this;
    useDialog({ get value() { return page.$refs.card; } }, () => this.modal.isOpen, () => { this.modal.isOpen = false; });
    this.initGameboard();
  },
  beforeUnmount() {
    this.isLeft = true;
    clearInterval(this.refreshTimer);
  },
  watch: {
    modal: {
      handler(newVal, oldVal) {
        if (newVal.content && newVal.content.unique && newVal.title == "Facts") {
          this.generatedQueries = this.generateQueries(newVal.content, this.access)
        }
      },
      deep: true,
    }
  },
  methods: {
    async initGameboard() {
        await this.readOperations();
        // The person can have left the page before the answer came
        if (!this.isLeft) this.refreshTimer = setInterval(() => this.getGameboardData(), 3000);
    },
    // The server may only be starting: without an answer the page asks again every five seconds, and says so once
    async readOperations(isAgain = false) {
        if (this.isLeft) return;
        try {
            const res = await this.$api.get("/api/v2/plugins/gameboard/ops");
            this.allTactics = res.data.tactics;
            this.hosts = res.data.hosts;
            this.redOps = res.data.red_ops;
            this.blueOps = res.data.blue_ops;
        } catch (error) {
            setTimeout(() => this.readOperations(true), 5000);
            if (!isAgain) this.showError(error, 'The operations could not be loaded');
        }
        if (this.allTactics) this.tactics = Object.keys(this.allTactics);
    },
    async getGameboardData() {
        const operations = { red: this.redOperation.id, blue: this.blueOperation.id };
        const render = (data) => {
            this.resetTables();
            this.shownOperations = operations;
            this.redOperation.state = data.red_op_state;
            this.blueOperation.state = data.blue_op_state;
            this.redOperation.points = data.points[0];
            this.blueOperation.points = data.points[1];
            this.access = data.access;
            this.dataExchanges = data.exchanges;
            this.exchanges.red = [];
            this.exchanges.blue = [];
            data.exchanges.forEach(([_, e]) => {
                if (e.red) this.exchanges.red = this.exchanges.red.concat(e.red);
                if (e.blue) this.exchanges.blue = this.exchanges.blue.concat(e.blue);
            });
            this.updateStats(data.exchanges);
        };
        if (operations.red && operations.blue) {
            const question = asked += 1;
            try {
                const res = await this.$api.post("/api/v2/plugins/gameboard/pieces", operations);
                // A late answer can be older than the board, or about operations that are no longer chosen
                if (question < shown || operations.red !== this.redOperation.id || operations.blue !== this.blueOperation.id) return;
                shown = question;
                render(res.data);
            } catch (error) {
                console.error(error);
            }
        }
    },
    handleTacticChange() {
        if (this.selectedTactic && this.selectedTactic in this.allTactics) {
            this.techniques = this.allTactics[this.selectedTactic];
        } else {
            toast({
              message: document.createTextNode("No techniques available for this tactic."),
              position: "bottom-right",
              type: "is-warning",
              dismissible: true,
              pauseOnHover: true,
              duration: 2000,
            });
        }
    },
    async handleSubmitDetection() {
        if (this.isSending) return;
        this.isSending = true;
        const submitDetectionCallback = (data) => {
            this.modal.isOpen = false;
            if (data.verified != false) {
                this.huntResults = `The information you entered matched correctly! Result:${data.message}`;
                toast({
                  message: document.createTextNode(this.huntResults),
                  position: "bottom-right",
                  type: "is-success",
                  dismissible: true,
                  pauseOnHover: true,
                  duration: 2000,
                });
            } else {
                this.huntResults = 'The information you entered did not match correctly.';
                toast({
                  message: document.createTextNode(this.huntResults),
                  position: "bottom-right",
                  type: "is-danger",
                  dismissible: true,
                  pauseOnHover: true,
                  duration: 2000,
                });
            }
        };
        try {
            const res = await this.$api.post("/api/v2/plugins/gameboard/detection", {
                host: this.selectedHost,
                technique: this.selectedTechnique,
                verify: this.detectByGuid ? 'guid' : 'pid',
                info: this.detectionID,
                redOpId: this.redOperation.id,
                blueOpId: this.blueOperation.id,
            });
            submitDetectionCallback(res.data);
        } catch (error) {
            this.showError(error, 'The detection was not added');
        } finally {
            this.isSending = false;
        }
    },
    resetTables() {
        this.exchanges = {
            red: [],
            blue: []
        };
        this.stats = {
            true_pos: '-',
            false_pos: '-',
            false_neg: '-',
        };
    },
    async getOutput(operationID, linkID) {
        function loadResults(data) {
            return data.result ? b64DecodeUnicode(data.result) : '';
        }
        try {
            const res = await this.$api.get(`/api/v2/operations/${encodeURIComponent(operationID)}/links/${encodeURIComponent(linkID)}/result`);
            if (this.modal.content?.id === linkID) this.linkOutput = loadResults(res.data);
        } catch (error) {
            if (this.modal.content?.id === linkID) this.showError(error, 'The output of this command could not be read');
        }
    },
    openModal(title, data = {}, operationID = '') {
        this.modal.title = title;
        if (data) this.modal.content = data;
        this.linkOutput = '';
        if (title.includes('Fact') && data.id) this.getOutput(operationID, data.id);
        this.modal.isOpen = true;
    },
    updateStats(exchanges) {
        // Counts each process once. A step of the blue team has an id. An entry without one only holds the points that blue lost
        const counts = { true_pos: 0, false_pos: 0, false_neg: 0 };
        exchanges.forEach(([_, { red, blue }]) => {
            if (red.length === 0) counts.false_pos += 1;
            else if (blue.some((step) => step.id)) counts.true_pos += 1;
            else counts.false_neg += 1;
        });
        // Rounds the running sum, not each share, so that the three always add up to 100. Without a process they stay "-"
        let counted = 0;
        let shown = 0;
        Object.entries(counts).forEach(([name, count]) => {
            counted += count;
            const share = Math.round((counted / exchanges.length) * 100) - shown;
            shown += share;
            if (exchanges.length > 0) this.stats[name] = `${share}%`;
        });
    },
    async createAnalytic(analytic) {
        if (this.isSending) return;
        this.isSending = true;
        const handleAnalyticCallback = (data) => {
            this.modal.isOpen = false;
            toast({
              message: document.createTextNode("Custom analytic created; Operation started."),
              position: "bottom-right",
              type: "is-success",
              dismissible: true,
              pauseOnHover: true,
              duration: 2000,
            });
        };
        try {
            const res = await this.$api.post("/api/v2/plugins/gameboard/analytic", analytic);
            handleAnalyticCallback(res.data);
        } catch (error) {
            this.showError(error, 'The analytic was not created');
        } finally {
            this.isSending = false;
        }
    },
    showError(error, message) {
        console.error(error);
        toast({
          message: document.createTextNode(`${message}. ${error.response?.data?.error || ''}`),
          position: "bottom-right",
          type: "is-danger",
          dismissible: true,
          pauseOnHover: true,
          duration: 3000,
        });
    },
    generateQueries(link, opType) {
        if (!link || !opType) return {};
        let splunkQueries = [];
        let elkQueries = [];
        if (opType === 'blue') {
            this.generateSpecific('ProcessId', link.pin, link.finish, splunkQueries, elkQueries);
            link.facts.forEach((fact) => {
                if (fact.trait === 'host.process.guid') {
                    this.generateSpecific('ProcessGuid', `"{${fact.value}}"`, link.finish, splunkQueries, elkQueries);
                }
                if (fact.trait === 'host.process.recordid') {
                    this.generateSpecific('RecordNumber', fact.value, link.finish, splunkQueries, elkQueries);
                }
            });
        } else {
            this.generateSpecific('ProcessId', link.pid, link.finish, splunkQueries, elkQueries);
            this.generateSpecific('CommandLine', `"*${link.command.split(' ')[0]}*"`, link.finish, splunkQueries, elkQueries);
            if (link.executor.name === 'psh') {
                this.generateSpecific('CommandLine', '"*powershell*"', link.finish, splunkQueries, elkQueries);
            }
        }
        return {
            Splunk: splunkQueries,
            ELK: elkQueries
        };
    },
    generateSpecific(field, value, finish, splunkQueries, elkQueries) {
        splunkQueries.push(this.generateSplunkQuery(field, value, finish));
        elkQueries.push(this.generateELKQuery(field, value));
    },
    generateSplunkQuery(field, value, finish) {
        let earliest = this.incrementTime(finish, -5);
        let latest = this.incrementTime(finish, 5);
        return `source="XmlWinEventLog:Microsoft-Windows-Sysmon/Operational" ${field} = ${value} earliest="${earliest}" latest="${latest}" | table _time, Image, ProcessId, CommandLine, ParentProcessId, ParentProcessGuid, ParentCommandLine, User, Computer | sort _time`;
    },
    incrementTime(finishTime, increment) {
        let converted = new Date(finishTime);
        converted.setSeconds(converted.getSeconds() + increment);
        return this.formatSplunkTime(converted);
    },
    formatSplunkTime(time) {
        return `${time.getMonth() + 1}/${time.getDate()}/${time.getFullYear()}:${time.toString().split(' ')[4]}`;
    },
    generateELKQuery(field, value) {
        return `event_data.${field}: ${value}`;
    },
  },
}
</script>

<template lang="pug">
div(ref="gameboardHeader")
    h2
        | Gameboard
        sub.is-size-7.pl-1 red vs. blue exercises
    p
        | Monitor red-and-blue team operations during an exercise to see if blue can detect, respond, and
        | shut down a red-team adversary.
    hr
div#gameboardPage
    .board-row.is-head
        .board-side.is-red-side
            .board-team
                .board-score
                    font-awesome-icon.is-red-team(icon="fas fa-user" title="Red team")
                    span(v-text="redOperation.points < 0 ? '-' : ''")
                    .points-card.has-background-black-ter(title="Red team points", v-text="Math.floor(Math.abs(redOperation.points / 10))")
                    .points-card.has-background-black-ter(title="Red team points", v-text="Math.abs(redOperation.points % 10)")
                label.mb-1.is-size-7(for="red-op-select") Operation
                .select.is-small
                    select#red-op-select(v-model="redOperation.id", @change="getGameboardData")
                        option(value="") Select a red op
                        template(v-for="op in redOps", :key="op.id")
                            option(:value="op.id", v-text="op.name + ' - ' + op.start")
                label.is-size-7.mt-2(for="red-op-select", v-show="redOperation.state", :class="{'has-text-success': redOperation.state === 'running', 'has-text-warning': redOperation.state !== 'running'}", v-text="'is ' + redOperation.state")
        .board-middle.has-text-centered
            table.table.stats-table.mb-5
                tbody
                    tr
                        th
                        th +
                        th -
                        th
                    tr
                        th T
                        td.is-blue-team.has-background-black(title="True Positive", v-text="stats.true_pos")
                        td.is-blue-team.has-background-black(title="True Negative") 0%
                        th T
                    tr
                        th F
                        td.is-red-team.has-background-black(title="False Positive", v-text="stats.false_pos")
                        td.is-red-team.has-background-black(title="False Negative", v-text="stats.false_neg")
                        th F
            button.button.is-primary.is-small(@click="openModal('Analytic')")
                span.icon.is-small
                    font-awesome-icon(icon="fas fa-pencil-alt")
                span Custom Analytic
        .board-side.is-blue-side
            .board-team
                .board-score
                    font-awesome-icon.is-blue-team(icon="fas fa-user" title="Blue team")
                    span(v-text="blueOperation.points < 0 ? '-' : ''")
                    .points-card.has-background-black-ter(title="Blue team points", v-text="Math.floor(Math.abs(blueOperation.points) / 10)")
                    .points-card.has-background-black-ter(title="Blue team points", v-text="Math.abs(blueOperation.points % 10)")
                label.mb-1.is-size-7(for="blue-op-select") Operation
                .select.is-small
                    select#blue-op-select(v-model="blueOperation.id", @change="getGameboardData")
                        option(value="") Select a blue op
                        template(v-for="op in blueOps", :key="op.id")
                            option(:value="op.id", v-text="op.name + ' - ' + op.start")
                label.is-size-7.mt-2(for="blue-op-select", v-show="blueOperation.state", :class="{'has-text-success': blueOperation.state === 'running', 'has-text-warning': blueOperation.state !== 'running'}", v-text="'is ' + blueOperation.state")
                template(v-if="exchanges.blue.length > 0")
                    button.button.is-primary.is-blue-team.is-small.mt-3(@click="openModal('Add External Detection')")
                        span.icon.is-small
                            font-awesome-icon(icon="fas fa-plus")
                        span External Detection
    p.is-italic.has-text-centered(v-if="exchanges.blue.length < 1 && exchanges.red.length < 1") No exchanges to show.
    template(v-if="redOperation.id.length > 0 && blueOperation.id.length > 0 && exchanges.red && exchanges.blue")
        //- One process: what red did, its number, what blue did. A step and its points stand on one line
        .board-row(v-for="(exchange, index) in dataExchanges", :key="'exchange-' + index")
            .board-side.is-red-side
                .board-step(v-for="redOp in exchange[1].red")
                    .card.has-red-line.has-text-centered(@click="openModal('Facts', redOp, shownOperations.red)", :class="{'is-red-team': access === 'red', 'has-background-black-ter': access !== 'red'}")
                        button.facts-link.has-text-white(v-text="redOp.ability.name")
                        template(v-if="access === 'red'")
                            div.is-flex.is-flex-direction-column
                                span(v-text="getHumanFriendlyTimeISO8601(redOp.finish)")
                                span.is-italic(v-text="redOp.paw")
                        template(v-if="access === 'blue'")
                            div.is-italic(v-text="redOp.ability.technique_id")
                        span.facts-star(v-show="access === 'red' && redOp.facts.length > 0" title="Has facts") ★
                    .is-red-team.points-container(v-text="redOp.points.value >= 0 ? '+' + redOp.points.value : redOp.points.value")
            .board-middle.process-column
                template(v-if="exchange[1].red.length > 0 && exchange[1].blue.length > 0")
                    div.has-background-black-ter.points-card.has-text-centered(title="Process ID")
                        p.mb-0.is-size-7 pid
                        p.is-italic(v-text="exchange[0]")
            .board-side.is-blue-side
                .board-step(v-for="blueOp in exchange[1].blue")
                    .is-blue-team.points-container(v-text="blueOp.points.value >= 0 ? '+' + blueOp.points.value : blueOp.points.value")
                    template(v-if="exchange[1].blue[0].finish")
                        .card.has-blue-line.has-text-centered(role="button" tabindex="0" @click="openModal('Facts', blueOp, shownOperations.blue)" @keydown.enter.prevent="openModal('Facts', blueOp, shownOperations.blue)" @keydown.space.prevent="openModal('Facts', blueOp, shownOperations.blue)", :class="{'is-blue-team': access === 'blue', 'has-background-black-ter': access !== 'blue'}")
                            template(v-if="access === 'red'")
                                span.is-italic(v-text="blueOp.ability && blueOp.ability.name ? blueOp.ability.name : 'Click for more details.'")
                            template(v-if="access === 'blue'")
                                div.is-flex.is-flex-direction-column
                                    span.is-italic(v-text="blueOp.ability && blueOp.ability.name ? blueOp.ability.name : 'Click for more details.'")
                                    span(v-text="blueOp.finish ? getHumanFriendlyTimeISO8601(blueOp?.finish) : ''")
                                    span.is-italic(v-text="blueOp?.paw")
                            span.facts-star(v-show="access === 'blue' && blueOp?.facts?.length > 0" title="Has facts") ★

// MODAL
template(v-if="modal.isOpen")
    .modal.is-active.gameboard-window
        .modal-background(@click="modal.isOpen = false; modal.content = {}")
        .modal-card(ref="card" role="dialog" aria-modal="true" :aria-label="modal.title")
            header.modal-card-head
                p.modal-card-title(v-text="modal.title")
            section.modal-card-body
                template(v-if="modal.title.includes('Analytic')")
                    div
                        .modal-form
                            div
                                label(for="analytic-name") Analytic name
                                .modal-form-fields
                                    input.input.is-small(id="analytic-name", v-model="analytic.name" required)
                            div
                                label(for="analytic-query") Query
                                .modal-form-fields
                                    input.input.is-small(id="analytic-query", v-model="analytic.query" required)
                template(v-if="modal.title.includes('Detection')")
                    div
                        .modal-form
                            div
                                label(for="host-select") Host
                                .modal-form-fields
                                    .select.is-small.is-fullwidth
                                        select#host-select(v-model="selectedHost")
                                            option(value="") Select a host
                                            template(v-for="host in hosts", :key="host")
                                                option(:value="host") {{ host }}
                            div
                                label(for="tactic-select") Tactic
                                .modal-form-fields
                                    .select.is-small.is-fullwidth
                                        select#tactic-select(v-model="selectedTactic", @change="handleTacticChange()")
                                            option(value="") Select a tactic
                                            template(v-for="tactic in tactics", :key="tactic")
                                                option(v-text="tactic")
                            div
                                label(for="technique-select") Technique
                                .modal-form-fields
                                    .select.is-small.is-fullwidth
                                        select#technique-select(v-model="selectedTechnique")
                                            option(value="") Select a technique
                                            template(v-for="technique in techniques", :key="technique[0]")
                                                option(:value="technique[0]", v-text="technique[0] + ': ' + technique[1]")
                            div
                                label(for="detection-id-input" v-tooltip="'In order to add a manual Sysmon GUID detection, a blue agent must have been running on the target system during the red operation.'")
                                    span.has-tooltip-multiline.has-tooltip-right
                                    | Detect-by ID
                                .modal-form-fields#detection-id-choice
                                    input(type="radio", id="detection-by-pid", :checked="detectByGuid === 0" @click="detectByGuid = 0")
                                    label(for="detection-by-pid") pid
                                    input(type="radio", id="detection-by-guid", :checked="detectByGuid === 1" @click="detectByGuid = 1")
                                    label(for="detection-by-guid") guid
                            div
                                label(v-show="detectByGuid == '0'", for="detection-id-choice") pid
                                label(v-show="detectByGuid == '1'", for="detection-id-choice") guid
                                .modal-form-fields
                                    input#detection-id-input.input.is-small(v-model="detectionID")
                template(v-if="modal.title.includes('Facts') && modal.content")
                    div
                        template(v-if="modal.content.unique")
                            div
                                .modal-form
                                    template(v-if="modal.content.unique")
                                        div
                                            label(for="fact-unique") Unique
                                            .modal-form-fields
                                                input.input.is-small(id="fact-unique", :value="modal.content.unique" readonly)
                                    template(v-if="modal.content.ability && modal.content.ability.technique_id && modal.content.ability.technique_name")
                                        div
                                            label(for="fact-command") Command
                                            .modal-form-fields
                                                input.input.is-small(id="fact-command", :value="modal.content.ability.technique_id + ': ' + modal.content.ability.technique_name" readonly)
                                    template(v-if="modal.content.output")
                                        div
                                            label(for="fact-output") Output
                                            .modal-form-fields(v-show="modal.content.output !== 'False'")
                                                input.input.is-small(id="fact-output", :value="linkOutput" readonly)
                                            .modal-form-fields(v-show="modal.content.output === 'False'")
                                                input.input.is-italic.is-small(id="fact-output", :value="'No output'" readonly)
                        template(v-if="modal.content.points && modal.content.points.reason")
                            div
                                .modal-form
                                    div
                                        label(for="fact-reason") Reason
                                        .modal-form-fields
                                            input.input.is-small(id="fact-reason", :value="modal.content.points.reason" readonly)
                        template(v-if="modal.content.unique")
                            div
                                .modal-form-group-header
                                    button.button.is-small.mb-3(@click="expandQueries = !expandQueries", :class="expandQueries ? 'expanded' : 'collapsed'")
                                        span Suggested Queries
                                        span.icon.is-small
                                            font-awesome-icon(:icon="expandQueries ? 'fas fa-angle-down' : 'fas fa-angle-right'")
                                .modal-form(v-show="expandQueries")
                                    template(v-if="generatedQueries && generatedQueries.ELK && generatedQueries.ELK.length > 0")
                                        div
                                            label(for="fact-elk-queries") ELK Queries
                                            .modal-form-fields#fact-elk-queries
                                                template(v-for="(query, index) in generatedQueries.ELK", :key="'query-elk-' + index")
                                                    input.input.is-small.mb-2(:value="query" readonly)
                                    template(v-if="generatedQueries && generatedQueries.Splunk && generatedQueries.Splunk.length > 0")
                                        div
                                            label(for="fact-splunk-queries") Splunk Queries
                                            .modal-form-fields#fact-splunk-queries
                                                template(v-for="(query, index) in generatedQueries.Splunk", :key="'query-splunk-' + index")
                                                    textarea.textarea.is-small.mb-2(:value="query" readonly)
            footer.modal-card-foot
                nav.level
                    .level-left
                        template(v-if="!modal.title.includes('Facts')")
                            .level-item
                                button.button.is-small(@click="modal.isOpen = false") Cancel
                        template(v-if="modal.title.includes('Facts')")
                            .level-item
                                button.button.is-small(@click="modal.isOpen = false; modal.content = {}") Close
                    .level-right
                        template(v-if="access === 'red' && modal.title.includes('Facts')")
                            button.button.is-small.is-primary(@click="modal.isOpen = false; openModal('Analytic')") Create Analytic
                        template(v-if="modal.title.includes('Analytic')")
                            button.button.is-small.is-primary(@click="createAnalytic(analytic)" :disabled="isSending") Save
                        template(v-if="modal.title.includes('Detection')")
                            button.button.is-small.is-primary(@click="handleSubmitDetection()" :disabled="isSending") Submit
</template>

<style>
    #gameboardPage {
        /* The line between a step and its points */
        --board-line: clamp(0.75rem, 3vw, 4rem);
    }

    #gameboardPage .is-red-team {
        color: #ea1543;
    }

    #gameboardPage .is-blue-team {
        color: #4C4CF2;
    }

    /* Red on the left, blue on the right, both as wide, and between them the process or the numbers */
    #gameboardPage .board-row {
        display: flex;
        justify-content: center;
        gap: 1rem;
    }

    #gameboardPage .board-row.is-head {
        margin: 1rem 0;
    }

    #gameboardPage .board-side {
        flex: 1 1 0;
        min-width: 0;
        display: flex;
        flex-direction: column;
        justify-content: center;
        gap: 0.5rem;
        padding: 0.75rem 0;
    }

    #gameboardPage .is-head .board-side {
        justify-content: flex-start;
    }

    #gameboardPage .is-red-side {
        align-items: flex-end;
    }

    #gameboardPage .is-blue-side {
        align-items: flex-start;
    }

    #gameboardPage .board-middle {
        flex: none;
    }

    #gameboardPage .board-team {
        display: flex;
        flex-direction: column;
        align-items: center;
        max-width: 100%;
        font-weight: bold;
    }

    #gameboardPage .board-score {
        display: flex;
        align-items: center;
        gap: 0.5rem;
        margin-bottom: 0.5rem;
        font-size: var(--size-letter-title);
        line-height: 1.5;
    }

    #gameboardPage .board-score .points-card {
        padding: 0.25rem 0.5rem;
    }

    /* The line runs behind the number of the process, so that both rows of it belong together */
    #gameboardPage .process-column {
        width: 6rem;
        position: relative;
        display: flex;
        align-items: center;
        justify-content: center;
    }

    #gameboardPage .process-column:has(.points-card)::before {
        content: "";
        position: absolute;
        top: 0;
        bottom: 0;
        left: 50%;
        width: 2px;
        background-color: #242424;
    }

    #gameboardPage .process-column .points-card {
        position: relative;
        max-width: 100%;
        min-width: 4rem;
        padding: 0.5rem;
        overflow-wrap: anywhere;
    }

    #gameboardPage .points-card {
        border-radius: 5px;
    }

    #gameboardPage .board-step {
        display: flex;
        align-items: center;
        gap: var(--board-line);
        max-width: 100%;
    }

    #gameboardPage .card {
        position: relative;
        cursor: pointer;
        border-radius: 2px;
        color: white;
        flex: 0 1 auto;
        width: var(--size-field);
        min-width: 0;
        min-height: 5rem;
        padding: 0.5rem 1.5rem;
        display: flex;
        flex-direction: column;
        justify-content: center;
        font-size: 0.95rem;
        line-height: 1.5;
        /* An ordinary word stays whole, a very long name breaks */
        overflow-wrap: anywhere;
    }

    #gameboardPage .facts-star {
        position: absolute;
        top: 0.25rem;
        right: 0.4rem;
        line-height: 1;
    }

    #gameboardPage .card.is-red-team, #gameboardPage .points-container.is-red-team {
        background-color: #ea1543;
        color: white;
    }

    #gameboardPage button.is-blue-team, #gameboardPage .card.is-blue-team, #gameboardPage .points-container.is-blue-team {
        background-color: #4C4CF2;
        color: white;
    }

    /* The line from the edge of the card to the points, however wide the card is */
    #gameboardPage .card.has-red-line::after,
    #gameboardPage .card.has-blue-line::before {
        content: "";
        width: var(--board-line);
        height: 3px;
        position: absolute;
        top: 50%;
    }

    #gameboardPage .card.has-red-line::after {
        background: #ea1543;
        left: 100%;
    }

    #gameboardPage .card.has-blue-line::before {
        background: #4C4CF2;
        right: 100%;
    }

    #gameboardPage .points-container {
        flex: none;
        box-sizing: border-box;
        min-width: 4rem;
        padding: 0.5rem;
        border-radius: 2rem;
        font-size: var(--size-letter-title);
        line-height: 1.5;
        text-align: center;
        white-space: nowrap;
    }

    #gameboardPage .facts-link {
        line-height: inherit;
        border: none;
        background-color: transparent;
        font-size: 1em;
        text-decoration: underline;
        cursor: pointer;
        overflow-wrap: anywhere;
    }

    #gameboardPage .stats-table {
        background-color: #161616;
    }

    #gameboardPage .stats-table th, #gameboardPage .stats-table td {
        text-align: center;
        border: none;
    }

    #gameboardPage .stats-table tr:nth-child(2) td {
        border-bottom: 2px solid #ffffffa1 !important;
    }

    #gameboardPage .stats-table td:nth-child(2) {
        border-right: 2px solid #ffffffa1 !important;
    }

    .gameboard-window .modal-form > div {
        margin-bottom: 0.75rem;
    }

    .gameboard-window #detection-id-choice label {
        margin: 0 1.5rem 0 0.4rem;
    }

    .gameboard-window .modal-card-foot .level {
        width: 100%;
    }
</style>
