output "api_id" {
  value = aws_apigatewayv2_api.http.id
}

output "api_endpoint" {
  value = aws_apigatewayv2_api.http.api_endpoint
}

output "stage_id" {
  value = aws_apigatewayv2_stage.default.id
}

output "function_name" {
  value = aws_lambda_function.function.function_name
}
