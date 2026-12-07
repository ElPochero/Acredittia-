param(
    [ValidateSet("", "azure", "aws", "gcp", "compose")]
    [string]$Provider = "",
    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$')]
    [string]$ImageTag = "v26",
    [switch]$SkipBuild,
    [switch]$DeployFrontend
)

$RepoRoot = (Resolve-Path "$PSScriptRoot\..\..").Path
Set-Location $RepoRoot

if (-not $Provider) {
    $Provider = if ($env:CLOUD_PROVIDER -and $env:CLOUD_PROVIDER -ne "local" -and $env:CLOUD_PROVIDER -ne "custom") {
        $env:CLOUD_PROVIDER
    } else {
        "azure"
    }
}

function Assert-Ok {
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

switch ($Provider) {
    "azure" {
        $Registry = if ($env:ACR_LOGIN_SERVER) { $env:ACR_LOGIN_SERVER } else { "acredittiaregistry.azurecr.io" }
        $AcrName = $Registry.Split('.')[0]
        $Rg = if ($env:AZURE_RESOURCE_GROUP) { $env:AZURE_RESOURCE_GROUP } else { "rg-acredittia" }

        if (-not $SkipBuild) {
            Write-Host "Iniciando sesión en ACR ($AcrName)..."
            az acr login --name $AcrName; Assert-Ok

            docker build -t "${Registry}/acredittia-backend:latest" -t "${Registry}/acredittia-backend:${ImageTag}" ./backend; Assert-Ok
            docker push "${Registry}/acredittia-backend:latest"; Assert-Ok
            docker push "${Registry}/acredittia-backend:${ImageTag}"; Assert-Ok
        }

        az containerapp job update --resource-group $Rg --name acredittia-migrate --image "${Registry}/acredittia-backend:${ImageTag}"; Assert-Ok
        az containerapp job start --resource-group $Rg --name acredittia-migrate; Assert-Ok

        Start-Sleep -Seconds 30
        # Secretos (WHATSAPP_APP_SECRET, WHATSAPP_VERIFY_TOKEN, WORKER_DATABASE_URL, ARCO_HMAC_SECRET)
        # se gestionan vía Container App secrets / Key Vault, nunca en claro por CLI.
        az containerapp update --resource-group $Rg --name acredittia-api --image "${Registry}/acredittia-backend:${ImageTag}" --set-env-vars SCHEMA_VERSION_ESPERADA=26 SECRET_BACKEND=keyvault; Assert-Ok
        az containerapp update --resource-group $Rg --name acredittia-worker --image "${Registry}/acredittia-backend:${ImageTag}" --set-env-vars SCHEMA_VERSION_ESPERADA=26 SECRET_BACKEND=keyvault; Assert-Ok
        az containerapp job update --resource-group $Rg --name acredittia-cron-diario --image "${Registry}/acredittia-backend:${ImageTag}" --set-env-vars SCHEMA_VERSION_ESPERADA=26; Assert-Ok
        az containerapp job update --resource-group $Rg --name acredittia-cron-reportes --image "${Registry}/acredittia-backend:${ImageTag}" --set-env-vars SCHEMA_VERSION_ESPERADA=26; Assert-Ok
        az containerapp job update --resource-group $Rg --name acredittia-cron-purga --image "${Registry}/acredittia-backend:${ImageTag}" --set-env-vars SCHEMA_VERSION_ESPERADA=26; Assert-Ok

        if ($DeployFrontend -or $env:AZURE_FRONTEND_APP) {
            $FeApp = if ($env:AZURE_FRONTEND_APP) { $env:AZURE_FRONTEND_APP } else { "acredittia-web" }
            $ApiPublic = if ($env:NEXT_PUBLIC_API_URL) { $env:NEXT_PUBLIC_API_URL } else { "" }
            $ContactEmail = if ($env:NEXT_PUBLIC_CONTACT_EMAIL) { $env:NEXT_PUBLIC_CONTACT_EMAIL } else { "" }
            if (-not $SkipBuild) {
                docker build --build-arg "NEXT_PUBLIC_API_URL=${ApiPublic}" --build-arg "NEXT_PUBLIC_CONTACT_EMAIL=${ContactEmail}" -t "${Registry}/acredittia-frontend:${ImageTag}" ./frontend; Assert-Ok
                docker push "${Registry}/acredittia-frontend:${ImageTag}"; Assert-Ok
            }
            az containerapp update --resource-group $Rg --name $FeApp --image "${Registry}/acredittia-frontend:${ImageTag}"; Assert-Ok
        }
    }
    "aws" {
        $Region = if ($env:AWS_REGION) { $env:AWS_REGION } else { "us-east-1" }
        $Registry = $env:AWS_ECR_REGISTRY
        $Cluster = if ($env:AWS_ECS_CLUSTER) { $env:AWS_ECS_CLUSTER } else { "acredittia-cluster" }
        if (-not $Registry) { Write-Error "Define AWS_ECR_REGISTRY para desplegar en AWS"; exit 1 }

        if (-not $SkipBuild) {
            aws ecr get-login-password --region $Region | docker login --username AWS --password-stdin $Registry; Assert-Ok
            docker build -t "${Registry}/acredittia-backend:${ImageTag}" ./backend; Assert-Ok
            docker push "${Registry}/acredittia-backend:${ImageTag}"; Assert-Ok
        }

        aws ecs run-task --cluster $Cluster --launch-type FARGATE --task-definition acredittia-migrate; Assert-Ok
        aws ecs update-service --cluster $Cluster --service acredittia-api --force-new-deployment; Assert-Ok
        aws ecs update-service --cluster $Cluster --service acredittia-worker --force-new-deployment; Assert-Ok
    }
    "gcp" {
        $Region = if ($env:GCP_REGION) { $env:GCP_REGION } else { "us-central1" }
        $Image = $env:GCP_IMAGE
        if (-not $Image) { Write-Error "Define GCP_IMAGE (Artifact Registry URI) para desplegar en GCP"; exit 1 }

        if (-not $SkipBuild) {
            docker build -t $Image ./backend; Assert-Ok
            docker push $Image; Assert-Ok
        }

        gcloud run jobs execute acredittia-migrate --region $Region --wait; Assert-Ok
        gcloud run services update acredittia-api --image $Image --region $Region; Assert-Ok
        gcloud run services update acredittia-worker --image $Image --region $Region; Assert-Ok
    }
    "compose" {
        if ($SkipBuild) {
            docker compose --env-file .env -f infra/compose-prod/docker-compose.prod.yml up -d; Assert-Ok
        } else {
            docker compose --env-file .env -f infra/compose-prod/docker-compose.prod.yml up -d --build; Assert-Ok
        }
    }
}

Write-Host "¡Despliegue ($Provider) finalizado con éxito!"
