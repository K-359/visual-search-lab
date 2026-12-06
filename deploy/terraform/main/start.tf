# CPU機を起動する Lambda と、その関数 URL（ADR 0019）。
# 閉域網の外に置く唯一の入口なので、できることを CPU機の起動だけに絞る。
#
# - 関数 URL の認証は NONE。Lambda がヘッダー X-VSL-Token を SSM のトークンと比べる
# - トークンは本人が作って SSM に置く（Terraform では作らない。state に残さないため）
# - 同時実行数を1に絞る。悪用されても、できるのは起動だけで、CPU機は使われなければ30分で止まる

locals {
  start_name            = "${local.name}-start"
  start_token_parameter = "/${local.name}/start/token"
}

data "archive_file" "start" {
  type        = "zip"
  source_file = "${path.module}/../../aws/lambda/start/handler.py"
  output_path = "${path.module}/.build/start.zip"
}

data "aws_iam_policy_document" "lambda_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "start" {
  name               = local.start_name
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json
}

data "aws_iam_policy_document" "start" {
  statement {
    sid       = "StartCpuOnly"
    actions   = ["ec2:StartInstances"]
    resources = [aws_instance.cpu.arn]
  }
  statement {
    sid       = "ReadToken"
    actions   = ["ssm:GetParameter"]
    resources = ["${local.ssm_parameter_arn}${local.start_token_parameter}"]
  }
  statement {
    sid       = "WriteLogs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.start.arn}:*"]
  }
}

resource "aws_iam_role_policy" "start" {
  name   = "start-cpu"
  role   = aws_iam_role.start.id
  policy = data.aws_iam_policy_document.start.json
}

resource "aws_cloudwatch_log_group" "start" {
  name              = "/aws/lambda/${local.start_name}"
  retention_in_days = 30
}

resource "aws_lambda_function" "start" {
  function_name                  = local.start_name
  description                    = "CPU機を起動する（ADR 0019）"
  role                           = aws_iam_role.start.arn
  runtime                        = "python3.13"
  architectures                  = ["arm64"]
  handler                        = "handler.handler"
  filename                       = data.archive_file.start.output_path
  source_code_hash               = data.archive_file.start.output_base64sha256
  memory_size                    = 128
  timeout                        = 10
  reserved_concurrent_executions = 1

  environment {
    variables = {
      INSTANCE_ID     = aws_instance.cpu.id
      TOKEN_PARAMETER = local.start_token_parameter
    }
  }

  logging_config {
    log_format = "Text"
    log_group  = aws_cloudwatch_log_group.start.name
  }

  depends_on = [aws_iam_role_policy.start]
}

resource "aws_lambda_function_url" "start" {
  function_name      = aws_lambda_function.start.function_name
  authorization_type = "NONE"
}

# 関数 URL を認証なしで呼べるようにする（トークンは Lambda の中で確かめる）。
# 関数 URL からの呼び出しには、InvokeFunctionUrl と InvokeFunction の両方の許可が要る
resource "aws_lambda_permission" "start_url" {
  statement_id           = "AllowPublicFunctionUrl"
  action                 = "lambda:InvokeFunctionUrl"
  function_name          = aws_lambda_function.start.function_name
  principal              = "*"
  function_url_auth_type = "NONE"
}

resource "aws_lambda_permission" "start_invoke_via_url" {
  statement_id             = "AllowInvokeViaFunctionUrl"
  action                   = "lambda:InvokeFunction"
  function_name            = aws_lambda_function.start.function_name
  principal                = "*"
  invoked_via_function_url = true
}

output "start_url" {
  description = "CPU機を起動する関数 URL（iOS ショートカットから POST し、X-VSL-Token ヘッダーにトークンを入れる）"
  value       = aws_lambda_function_url.start.function_url
}
