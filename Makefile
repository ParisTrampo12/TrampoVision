.DEFAULT_GOAL := help

# Every target with a `##` description is phony (node_modules is the one real file target).
.PHONY: $(shell grep -hoE '^[a-zA-Z0-9_-]+:.*\#\#' $(MAKEFILE_LIST) | cut -d: -f1)

# $(call require,VAR,usage line): stop with the usage line when VAR is empty. Keep commas out of the usage line.
require = @test -n "$($(1))" || { echo 'usage: $(2)'; exit 1; }

help: ## Show this help
	@awk 'BEGIN {FS = ":.*## "} /^##@/ {printf "\n\033[1m%s\033[0m\n", substr($$0, 5)} /^[a-zA-Z0-9_-]+:.*## / {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)

##@ Develop

node_modules: package.json package-lock.json
	npm ci
	@touch node_modules

install: node_modules ## Install deps (also fetches MediaPipe assets, needs internet once)

dev: node_modules ## Start dev server on http://localhost:5173
	npm run dev

build: node_modules ## Typecheck + production build into dist/
	npm run build

preview: build ## Serve the production build locally
	npm run preview

clean: ## Remove build output
	rm -rf dist *.tsbuildinfo

distclean: clean ## Also remove node_modules and downloaded assets
	rm -rf node_modules public/mediapipe public/models

##@ Check

typecheck: node_modules ## Typecheck only
	npm run typecheck

lint: node_modules ## Lint with oxlint
	npm run lint

format: node_modules ## Format all files with Prettier
	npm run format

format-check: node_modules ## Check formatting (no writes)
	npm run format:check

test: node_modules ## Run unit tests once
	npm test

test-watch: node_modules ## Run tests in watch mode
	npx vitest

check: typecheck worker-check lint format-check test ## Typecheck, lint, format check, tests

ci: check build ## Everything CI runs

##@ Assets (the R2 bucket the review Worker serves; the upload reads R2_ACCOUNT_ID, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY, .env.local or .env)

assets-download: node_modules ## Re-download MediaPipe runtime + pose models into public/
	npm run fetch-assets

assets-bucket: node_modules ## Create the R2 bucket of the assets, once, before the first upload and the Worker deploy that binds it
	cd worker && npx wrangler r2 bucket create trampovision-assets --location weur

assets-upload: node_modules ## Upload models, wasm, samples: [SAMPLES=dir] [FORCE=1] [DRY_RUN=1]
	npm run assets-upload -- $(if $(SAMPLES),--samples $(SAMPLES)) $(if $(DRY_RUN),--dry-run) $(if $(FORCE),--force)

library-upload: node_modules ## Put the Trampoline-AQA clips in the library (shares bucket): [DIR=video-sample/Trampoline-AQA] [FORCE=1] [DRY_RUN=1]
	npm run library-upload -- $(if $(DIR),--dir $(DIR)) $(if $(DRY_RUN),--dry-run) $(if $(FORCE),--force)

assets-precompute: node_modules ## Analyze sample videos so the app skips the pose model: [SAMPLES=dir] [FORCE=1]
	@test -d node_modules/playwright-core || npm i --no-save playwright-core
	npm run precompute-samples -- $(if $(SAMPLES),--samples $(SAMPLES)) $(if $(FORCE),--force)

asset-remove: node_modules ## Delete from the host: make asset-remove NAME... [DRY_RUN=1]
	$(call require,ASSET_NAMES,make asset-remove synchro.mp4 [other ...] [DRY_RUN=1]  (a bucket path or a sample name; a name without extension removes the clip: .mp4 .MOV .pose.json))
	npm run asset-remove -- $(ASSET_NAMES) $(if $(DRY_RUN),--dry-run)

assets-remove: node_modules ## Delete a kind after a confirmation: [WHAT=videos|samples|models|wasm|all] [YES=1] [DRY_RUN=1]
	npm run assets-remove -- $(WHAT) $(if $(YES),--yes) $(if $(DRY_RUN),--dry-run)

# `make asset-remove synchro.mp4`: the other words of the command line are the names, not targets
ifneq ($(filter asset-remove,$(MAKECMDGOALS)),)
ASSET_NAMES := $(filter-out asset-remove,$(MAKECMDGOALS))
$(ASSET_NAMES):
	@:
endif

icons: node_modules ## Re-render the home-screen icons in public/ from the logo
	node scripts/icons.mjs

video-convert: ## Re-encode VIDEO=path/to.MOV to a Chrome-friendly H.264 .mp4 (needs ffmpeg)
	$(call require,VIDEO,make video-convert VIDEO=path/to/file.MOV)
	ffmpeg -y -i "$(VIDEO)" -c:v libx264 -crf 18 -pix_fmt yuv420p -g 15 -an -movflags +faststart "$(basename $(VIDEO)).mp4"

##@ Classifier evaluation

eval-fetch: ## Download the reviewed jumps to eval/export.ndjson (REVIEW_API_URL, REVIEW_TOKEN)
	$(call require,REVIEW_API_URL,set REVIEW_API_URL and REVIEW_TOKEN)
	$(call require,REVIEW_TOKEN,set REVIEW_API_URL and REVIEW_TOKEN)
	@mkdir -p eval
	@printf 'authorization: Bearer %s' "$$REVIEW_TOKEN" | curl -sf -H @- "$(REVIEW_API_URL)/export" -o eval/export.ndjson
	@wc -l eval/export.ndjson

eval-run: node_modules ## Score the classifier on reviewed jumps: FILE= [LABELS=dir] [BASELINE=f | SAVE=f]
	$(call require,FILE,make eval-run FILE=eval/export.ndjson [LABELS=eval/labels] [BASELINE=f.json | SAVE=f.json]  (get the file with: make eval-fetch))
	npx vite-node scripts/eval.ts $(FILE) $(if $(LABELS),--labels $(LABELS)) $(if $(BASELINE),--baseline $(BASELINE)) $(if $(SAVE),--save $(SAVE))

eval-consistency: node_modules ## Label-free rotation quality of jumps or a pose series: FILE= [BASELINE=f | SAVE=f]
	$(call require,FILE,make eval-consistency FILE=<dataset.json | export.ndjson | pose-series.json> [BASELINE=f.json | SAVE=f.json])
	npx vite-node scripts/consistency.ts $(FILE) $(if $(BASELINE),--baseline $(BASELINE)) $(if $(SAVE),--save $(SAVE))

# The local base of real test videos lives outside the repository (videos of real people): its folder is BASE or TRAMPOVISION_BASE.
BASE ?= $(TRAMPOVISION_BASE)

base-add: node_modules ## Add the videos of BASE/a-deposer to the local base's manifest: BASE= [DRY_RUN=1]
	$(call require,BASE,make base-add BASE=<folder of the local base> [DRY_RUN=1]  (or TRAMPOVISION_BASE))
	npx vite-node scripts/base-add.ts --base "$(BASE)" $(if $(DRY_RUN),--dry-run)

base-eval: node_modules ## Analyze clips of the local base, locally, into BASE/base/resultats/<date>/: BASE= [IDS=v001,v002] [COUNT=5] [MAX=s]
	$(call require,BASE,make base-eval BASE=<folder of the local base> [IDS=v001,v002] [COUNT=5] [MAX=s] [ENGINE=rtmpose] [SECOND=on] [REREAD=auto|on|off] [OUT=dir] [PORT=5191]  (or TRAMPOVISION_BASE))
	@test -d node_modules/playwright-core || npm i --no-save playwright-core
	npx vite-node scripts/base-eval.ts --base "$(BASE)" $(if $(IDS),--ids $(IDS)) $(if $(COUNT),--count $(COUNT)) $(if $(MAX),--max $(MAX)) $(if $(ENGINE),--engine $(ENGINE)) $(if $(SECOND),--second $(SECOND)) $(if $(REREAD),--reread $(REREAD)) $(if $(OUT),--out "$(OUT)") $(if $(PORT),--port $(PORT))

PYTHON ?= python

reference: ## Reference poses of a strong model (RTMPose-x, CPU) over the local base, vs the app: BASE= OUT= [IDS=] [APP=dir] [RATE=10] [MAX=s] [MODELE=yolox-s CONTRE=dir]
	$(call require,BASE,make reference BASE=<folder of the local base> OUT=<folder> [IDS=v009,v360] [APP=<folder of make base-eval>] [RATE=10] [PYTHON=venv/Scripts/python]  (see tools/reference/README.md))
	$(call require,OUT,make reference BASE=<folder of the local base> OUT=<folder> [IDS=v009,v360] [APP=<folder of make base-eval>] [RATE=10])
	$(PYTHON) tools/reference/reference.py --base "$(BASE)" --out "$(OUT)" $(if $(IDS),--ids $(IDS)) $(if $(APP),--app "$(APP)") $(if $(RATE),--rate $(RATE)) $(if $(MAX),--max $(MAX)) $(if $(MODELE),--modele $(MODELE)) $(if $(CONTRE),--contre "$(CONTRE)")

banc: ## One score of an app engine on a frozen set of videos (tools/reference/banc.py): JEU= OUT= [ENGINE=] [REREAD=on|off] [MODE=tel|serveur] [CONTRE=score.json]
	$(call require,JEU,make banc JEU=<frozen set .json outside the repo> OUT=<folder> [ENGINE=rtmpose-humanart] [REREAD=on|off] [CONTRE=<folder>/score.json] [PYTHON=venv/Scripts/python]  (see tools/reference/README.md))
	$(call require,OUT,make banc JEU=<frozen set .json> OUT=<folder> [ENGINE=rtmpose-humanart] [REREAD=on|off] [CONTRE=<folder>/score.json])
	@test -z "$(ENGINE)" || test -d node_modules/playwright-core || npm i --no-save playwright-core
	$(PYTHON) tools/reference/banc.py --jeu "$(JEU)" --sortie "$(OUT)" $(if $(ENGINE),--moteur $(ENGINE)) $(if $(REREAD),--relecture $(REREAD)) $(if $(MODE),--mode $(MODE)) $(if $(CONTRE),--contre "$(CONTRE)")

planche: ## Contact sheets of the jumper chosen by the reference, per video of a frozen set (tools/reference/planche.py): JEU= OUT= [IDS=] [PARTIES=]
	$(call require,JEU,make planche JEU=<frozen set .json outside the repo> OUT=<folder outside the repo> [IDS=<id>,<id>] [PARTIES=aqa] [PYTHON=venv/Scripts/python]  (see tools/reference/README.md))
	$(call require,OUT,make planche JEU=<frozen set .json> OUT=<folder outside the repo> [IDS=<id>,<id>] [PARTIES=aqa])
	$(PYTHON) tools/reference/planche.py --jeu "$(JEU)" --out "$(OUT)" $(if $(IDS),--ids $(IDS)) $(if $(PARTIES),--parties $(PARTIES))

reference-test: ## Unit tests of the reference analysis (needs numpy)
	$(PYTHON) -m unittest discover -s tools/reference

factory-test: ## Unit tests of the nightly experiment factory (tools/factory, stdlib only; one more test when OpenCV is there)
	$(PYTHON) -m unittest discover -s tools/factory

nommage-test: ## Unit tests of what names the skills for the factory (tools/nommage, needs numpy)
	$(PYTHON) -m unittest discover -s tools/nommage

amont-test: ## Unit tests of the daily upstream follow-up (tools/amont, stdlib only)
	$(PYTHON) -m unittest discover -s tools/amont

amont: ## Try the merge of the upstream repo and run the checks, writing nothing (tools/amont/README.md): [VERIFIER="make check"]
	$(PYTHON) tools/amont/amont.py verifier --verifier "$(or $(VERIFIER),make check)"

factory-recherche: ## Whether a research pass of the factory is due, or run one (tools/factory/README.md, #39): CONFIG= [PASSE=1]
	$(call require,CONFIG,make factory-recherche CONFIG=<factory config .json outside the repo> [PASSE=1]  (see tools/factory/README.md))
	$(PYTHON) tools/factory/recherche.py $(if $(PASSE),passe,doit) --config "$(CONFIG)"

factory-night: ## One night of the experiment factory, by hand (tools/factory/README.md): CONFIG= [ESSAI=1]
	$(call require,CONFIG,make factory-night CONFIG=<factory config .json outside the repo> [ESSAI=1]  (see tools/factory/README.md))
	pwsh -NoProfile -File tools/factory/nuit.ps1 -Config "$(CONFIG)" $(if $(ESSAI),-Essai)

eval-competition: node_modules ## Synthetic check of fast skills (doubles, triples, a pose model that fails): [ROUTINES=80] [FPS=30,25] [PLAIN=1]
	npx vite-node scripts/competition.ts $(if $(ROUTINES),--routines $(ROUTINES)) $(if $(FPS),--fps $(FPS)) $(if $(PLAIN),--plain)

eval-fusion: node_modules ## Replay the pose check and the merge of two saved analyses of one clip: FIRST= SECOND= [ALL=1]
	$(call require,FIRST,make eval-fusion FIRST=mediapipe.json SECOND=rtmpose.json [ALL=1])
	$(call require,SECOND,make eval-fusion FIRST=mediapipe.json SECOND=rtmpose.json [ALL=1])
	npx vite-node scripts/fusion-eval.ts $(FIRST) $(SECOND) $(if $(ALL),--all)

eval-label-sheet: node_modules ## Labeling sheet, blank labels, filmstrip commands: FILE= [VIDEO=clip] [STRIPS=1]
	$(call require,FILE,make eval-label-sheet FILE=eval/x.dataset.json [VIDEO=clip.mp4] [STRIPS=1])
	npx vite-node scripts/label-sheet.ts $(FILE) $(if $(VIDEO),--video $(VIDEO)) $(if $(STRIPS),--strips)

notation-clips: node_modules ## Short clips per jump for the PT12 jump rating page (needs ffmpeg; never commit them): FILE= VIDEO= [OUT=eval/notation-clips] [DRY_RUN=1]
	$(call require,FILE,make notation-clips FILE=eval/x.dataset.json VIDEO=clip.mp4 [OUT=dir] [DRY_RUN=1])
	$(call require,VIDEO,make notation-clips FILE=eval/x.dataset.json VIDEO=clip.mp4 [OUT=dir] [DRY_RUN=1])
	npx vite-node scripts/notation-clips.ts $(FILE) --video $(VIDEO) $(if $(OUT),--out $(OUT)) $(if $(DRY_RUN),--dry-run)

notation-pistes: node_modules ## Pistes for rating-page jumps cut without a proposition (website#199): JUMPS= RESULTS= [OUT=eval/notation-pistes]
	$(call require,JUMPS,make notation-pistes JUMPS=jumps.json RESULTS=<folder>[,<folder>] [OUT=dir])
	$(call require,RESULTS,make notation-pistes JUMPS=jumps.json RESULTS=<folder>[,<folder>] [OUT=dir])
	npx vite-node scripts/notation-pistes.ts --jumps "$(JUMPS)" --results "$(RESULTS)" $(if $(OUT),--out "$(OUT)")

notation-plan: node_modules ## Replace the rating page's clips without losing a rating (website#181): ONLINE= CLIPS= RESULTS= [REFERENCE=] [WRITE=1]
	$(call require,ONLINE,make notation-plan ONLINE=online.json CLIPS=<folder of make notation-clips> RESULTS=<folder>[,<folder>] [REFERENCE=<folder>] [WRITE=1])
	$(call require,CLIPS,make notation-plan ONLINE=online.json CLIPS=<folder> RESULTS=<folder> [REFERENCE=<folder>] [WRITE=1])
	$(call require,RESULTS,make notation-plan ONLINE=online.json CLIPS=<folder> RESULTS=<folder> [REFERENCE=<folder>] [WRITE=1])
	npx vite-node scripts/notation-plan.ts --online "$(ONLINE)" --clips "$(CLIPS)" --results "$(RESULTS)" $(if $(REFERENCE),--reference "$(REFERENCE)") $(if $(WRITE),--write)

eval-jev: node_modules ## Compare Jev with the classifier (needs TYPESAFE_API_KEY): FILE= [DEBUG=1] [ALL=1]
	$(call require,FILE,TYPESAFE_API_KEY=... make eval-jev FILE=eval/export.ndjson [DEBUG=1] [ALL=1])
	npx vite-node scripts/jev-eval.ts $(FILE) $(if $(DEBUG),--debug) $(if $(ALL),--all)

motion-eval: node_modules ## Run the motion detector over a real clip (needs ffmpeg): FILE= [SHEET=boxes.png] [EVERY=3] [CONFIG=json]
	$(call require,FILE,make motion-eval FILE=clip.mp4 [SHEET=boxes.png] [EVERY=3] [CONFIG=json])
	npx vite-node scripts/motion-eval.ts $(FILE) $(if $(SHEET),--sheet $(SHEET)) $(if $(EVERY),--every $(EVERY)) $(if $(CONFIG),--config '$(CONFIG)')

pose-eval: node_modules ## Check the choice of the jumper on a real clip (needs Chrome, ffmpeg): FILE= [MASKED=1] [ZOOM=1] [GPU=1] [FOCUSED=1] [NOLOOKS=1] [SHEET=chosen.png] [EVERY=3] [RATE=15] [POSES=5] [ATHLETES=1] [CACHE=f.json] [MAX=s]
	$(call require,FILE,make pose-eval FILE=clip.mp4 [MASKED=1] [ZOOM=1] [GPU=1] [FOCUSED=1] [NOLOOKS=1] [SHEET=chosen.png] [EVERY=3] [RATE=15] [POSES=5] [ATHLETES=1] [CACHE=f.json] [MAX=s])
	@test -d node_modules/playwright-core || npm i --no-save playwright-core
	npx vite-node scripts/pose-eval.ts $(FILE) $(if $(MASKED),--masked) $(if $(ZOOM),--zoom) $(if $(GPU),--gpu) $(if $(FOCUSED),--focused) $(if $(NOLOOKS),--no-looks) $(if $(SHEET),--sheet $(SHEET)) $(if $(EVERY),--every $(EVERY)) $(if $(RATE),--rate $(RATE)) $(if $(POSES),--poses $(POSES)) $(if $(ATHLETES),--athletes $(ATHLETES)) $(if $(CACHE),--cache $(CACHE)) $(if $(MAX),--max $(MAX))

pose-bench: node_modules ## Score the top-down pose models against RTMPose-x on real clips (needs Chrome): [CLIPS="a.mp4 b.mp4"] [CPU=1] [RATE=5] [BOXES=2] [MAX=s] [MODELS=ref,a,b] [CACHE=f.json]
	@test -d node_modules/playwright-core || npm i --no-save playwright-core
	npx vite-node scripts/pose-bench.ts $(CLIPS) $(if $(CPU),--cpu) $(if $(RATE),--rate $(RATE)) $(if $(BOXES),--boxes $(BOXES)) $(if $(MAX),--max $(MAX)) $(if $(MODELS),--models $(MODELS)) $(if $(CACHE),--cache $(CACHE))

##@ Review Worker

worker-check: node_modules ## Typecheck the Worker (worker/)
	cd worker && npx tsc -p .

worker-dev: node_modules ## Run it locally on :8799 (needs worker/.dev.vars)
	cd worker && npx wrangler d1 execute trampovision-review --local --file=schema.sql && npx wrangler dev --local --port 8799

worker-schema: node_modules ## Apply worker/schema.sql to the remote D1 database
	cd worker && npx wrangler d1 execute trampovision-review --remote --file=schema.sql

worker-deploy: node_modules ## Deploy it (worker-schema first when schema.sql changed)
	cd worker && npx wrangler deploy

worker-r2: node_modules ## Create the R2 bucket of the shared clips (EU) with its 90-day expiry, once, before the first deploy
	cd worker && npx wrangler r2 bucket create trampovision-shares --jurisdiction eu
	cd worker && npx wrangler r2 bucket lifecycle add trampovision-shares expire-shares shares/ --expire-days 90 --jurisdiction eu --force

worker-r2-prefix: node_modules ## Once, before deploying listed examples, on a bucket made earlier: the 90-day expiry covers shares/ only, so examples/ stays
	cd worker && npx wrangler r2 bucket lifecycle remove trampovision-shares --name expire-shares --jurisdiction eu
	cd worker && npx wrangler r2 bucket lifecycle add trampovision-shares expire-shares shares/ --expire-days 90 --jurisdiction eu --force
